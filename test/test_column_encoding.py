#!/usr/bin/env python3
"""Tests of the encoding of dict/list/object columns (enb.tables._encoding): exact round trips through the store,
the CSV export and the CSV import, and the safety model (stored data are never loaded with plain pickle).
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/10/20"

import dataclasses
import enb
import os
import pickle
import shutil
import tempfile
import time
import unittest

import numpy as np
import pandas as pd



@dataclasses.dataclass
class Point:
    x: int
    y: float
    tags: list
    nested: dict


class Custom:
    """Class with to_dict / from_dict."""

    def __init__(self, a, b):
        self.a, self.b = a, b

    def to_dict(self):
        return dict(a=self.a, b=self.b)

    @classmethod
    def from_dict(cls, d):
        return cls(**d)

    def __eq__(self, other):
        return isinstance(other, Custom) and (self.a, self.b) == (other.a, other.b)


class BadCustom(Custom):
    def to_dict(self):
        return dict(a=self.a, b=object())


class LiteralTable(enb.Table):
    @enb.tables.column_function(
        enb.tables.ColumnProperties("d", has_dict_values=True),
        enb.tables.ColumnProperties("l", has_iterable_values=True),
        enb.tables.ColumnProperties("p", object_class=Point),
        enb.tables.ColumnProperties("c", object_class=Custom))
    def set_columns(self, index, row):
        row["d"] = {1: 2, "k": (1, 2.5, "x"), 3.5: [1, [2, (3, 4)]], (1, 2): {7, 8}}
        row["l"] = [(index, 1), [2.0, 3], b"bytes", None, True, 1 + 2j]
        row["p"] = Point(x=index, y=index / 3, tags=[(1, 2), "a"], nested={5: (6, 7)})
        row["c"] = Custom(a=index, b=(index, [1.5]))


def make_path(directory):
    return os.path.join(directory, "persistence_LiteralTable.csv")


class TestSafeLoader(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.marker = os.path.join(self.tmp, "marker")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def malicious(self):
        marker = self.marker

        class Evil:
            def __reduce__(self):
                return os.system, (f"touch {marker}",)

        return pickle.dumps(Evil(), protocol=4)

    def test_globals_are_refused(self):
        payload = self.malicious()
        with self.assertRaises(pickle.UnpicklingError) as context:
            enb.tables._encoding.safe_loads(payload)
        self.assertIn("forbidden", str(context.exception))
        self.assertFalse(os.path.exists(self.marker), "nothing is executed")

    def test_literals_need_no_globals(self):
        value = {1: (2, [3.5, {4}]), "s": b"x", "n": None, "t": True, "f": frozenset({1}), "c": 1j, "inf": float("inf")}
        assert enb.tables._encoding.safe_loads(pickle.dumps(value, protocol=4)) == value

    def test_stored_block_with_malicious_pickle(self):
        """A block that carries a pickle with a global is rejected with a clear error naming the column."""
        csv_path = make_path(self.tmp)
        table = LiteralTable(index="i", csv_support_path=csv_path)
        table.get_df(target_indices=[1, 2])
        store = enb.tables._storage.get_store(table.persistence_folder, "__atable_index")
        stored = store.read_all()
        evil = stored.assign(p=[self.malicious()] * 2).loc[["(1,)"]]
        store.commit(list(stored.columns), updates=evil, forced_kinds={c: enb.tables._storage.KIND_BINARY for c in "dlpc"})
        store.release_writer()
        for column in ("d", "p"):
            table = LiteralTable(index="i", csv_support_path=csv_path)
            if column == "p":
                with self.assertRaises(enb.tables._encoding.ColumnEncodingError) as context:
                    table.get_df(target_indices=[1, 2])
                self.assertIn("'p'", str(context.exception))
                self.assertIn("forbidden", str(context.exception))
        self.assertFalse(os.path.exists(self.marker))

    def test_csv_cells_cannot_run_code(self):
        csv_path = make_path(self.tmp)
        table = LiteralTable(index="i", csv_support_path=csv_path)
        table.get_df(target_indices=[1, 2])
        table.export_csv()
        df = pd.read_csv(csv_path, dtype=str)
        df.loc[0, "d"] = f"__import__('os').system('touch {self.marker}')"
        df.to_csv(csv_path, index=False)
        shutil.rmtree(table.persistence_folder)
        enb.tables._storage._open_stores.clear()  # pylint: disable=protected-access
        with self.assertRaises(enb.tables._encoding.ColumnEncodingError) as context:
            LiteralTable(index="i", csv_support_path=csv_path).get_df(target_indices=[1, 2])
        self.assertIn("'d'", str(context.exception))
        self.assertFalse(os.path.exists(self.marker))
        self.assertFalse(os.path.exists(table.persistence_folder), "a failed import leaves no store")

    def test_legacy_pickled_object_cells_are_not_loaded(self):
        """Old CSVs hold the repr of pickled bytes for object columns: they are never unpickled, and the
        cells are considered missing (recomputed when needed)."""
        csv_path = make_path(self.tmp)
        table = LiteralTable(index="i", csv_support_path=csv_path)
        table.get_df(target_indices=[1, 2])
        table.export_csv()
        df = pd.read_csv(csv_path, dtype=str)
        df.loc[0, "p"] = repr(self.malicious())
        df.loc[1, "p"] = repr(pickle.dumps(Point(1, 2.0, [], {})))
        df.to_csv(csv_path, index=False)
        shutil.rmtree(table.persistence_folder)
        enb.tables._storage._open_stores.clear()  # pylint: disable=protected-access
        table = LiteralTable(index="i", csv_support_path=csv_path)
        loaded = table.load_saved_df()
        self.assertTrue(loaded["p"].isna().all())
        self.assertFalse(os.path.exists(self.marker))
        out = table.get_df(target_indices=[1, 2])
        self.assertEqual(list(out["p"]), [Point(x=1, y=1 / 3, tags=[(1, 2), "a"], nested={5: (6, 7)}),
                                          Point(x=2, y=2 / 3, tags=[(1, 2), "a"], nested={5: (6, 7)})])


class TestRoundTrips(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.csv_path = make_path(self.tmp)
        enb.tables._storage._open_stores.clear()  # pylint: disable=protected-access

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def check_rows(self, df, indices):
        for index, (_, row) in zip(indices, df.iterrows()):
            self.assertEqual(row["d"], {1: 2, "k": (1, 2.5, "x"), 3.5: [1, [2, (3, 4)]], (1, 2): {7, 8}})
            self.assertEqual(row["l"], [(index, 1), [2.0, 3], b"bytes", None, True, 1 + 2j])
            self.assertEqual(row["p"], Point(x=index, y=index / 3, tags=[(1, 2), "a"], nested={5: (6, 7)}))
            self.assertEqual(row["c"], Custom(a=index, b=(index, [1.5])))
            # Types are exact
            self.assertIs(type(row["d"][(1, 2)]), set)
            self.assertIs(type(row["l"][0]), tuple)
            self.assertIs(type(row["l"][1][0]), float)
            self.assertIs(type(row["l"][1][1]), int)
            self.assertIs(type(row["p"].tags[0]), tuple)
            self.assertIs(type(row["c"].b), tuple)

    def test_store_round_trip(self):
        indices = [3, 1, 2]
        LiteralTable(index="i", csv_support_path=self.csv_path).get_df(target_indices=indices, chunk_size=2)
        enb.tables._storage._open_stores.clear()  # pylint: disable=protected-access
        df = LiteralTable(index="i", csv_support_path=self.csv_path).get_df(target_indices=indices)
        self.assertEqual(len(df), 3)
        self.check_rows(df, indices)
        stored = enb.tables._storage.ParquetStore(enb.tables.persistence_folder_of(self.csv_path), "__atable_index").read_all()
        self.assertEqual(enb.tables._storage.ParquetStore(enb.tables.persistence_folder_of(self.csv_path), "__atable_index").kinds["p"],
                         enb.tables._storage.KIND_BINARY)
        self.assertIsInstance(stored["p"].iloc[0], bytes)

    def test_export_text_format(self):
        indices = [1, 2]
        LiteralTable(index="i", csv_support_path=self.csv_path).get_df(target_indices=indices)
        LiteralTable(index="i", csv_support_path=self.csv_path).export_csv()
        exported = pd.read_csv(self.csv_path, dtype=str)
        # The text of dict/list columns is the one previous enb versions wrote (str of the value)
        expected_d = str({1: 2, "k": (1, 2.5, "x"), 3.5: [1, [2, (3, 4)]], (1, 2): {7, 8}})
        self.assertEqual(exported["d"].iloc[0], expected_d)
        self.assertEqual(exported["l"].iloc[1], str([(2, 1), [2.0, 3], b"bytes", None, True, 1 + 2j]))
        # Objects are written as the repr of their dict form
        self.assertEqual(exported["p"].iloc[0], repr(dict(x=1, y=1 / 3, tags=[(1, 2), "a"], nested={5: (6, 7)})))
        self.assertEqual(exported["c"].iloc[1], repr(dict(a=2, b=(2, [1.5]))))
        # Cell for cell what DataFrame.to_csv writes for the same python values
        values = LiteralTable(index="i", csv_support_path=os.path.join(self.tmp, "x.csv")).get_df(
            target_indices=indices)[["d", "l"]]
        values.to_csv(os.path.join(self.tmp, "ref.csv"), index=False)
        reference = pd.read_csv(os.path.join(self.tmp, "ref.csv"), dtype=str)
        pd.testing.assert_frame_equal(exported[["d", "l"]], reference)

    def test_import_round_trip(self):
        indices = [1, 2, 3]
        LiteralTable(index="i", csv_support_path=self.csv_path).get_df(target_indices=indices)
        LiteralTable(index="i", csv_support_path=self.csv_path).export_csv()
        with open(self.csv_path, "rb") as csv_file:
            exported = csv_file.read()
        shutil.rmtree(enb.tables.persistence_folder_of(self.csv_path))
        enb.tables._storage._open_stores.clear()  # pylint: disable=protected-access
        table = LiteralTable(index="i", csv_support_path=self.csv_path)
        df = table.get_df(target_indices=indices)
        self.check_rows(df, indices)
        with open(self.csv_path, "rb") as csv_file:
            self.assertEqual(csv_file.read(), exported, "the imported CSV is not touched")
        # And exporting what was imported gives the same text
        table.export_csv(force=True)
        with open(self.csv_path, "rb") as csv_file:
            self.assertEqual(csv_file.read(), exported)

    def test_empty_cells(self):
        class Partial(enb.Table):
            def column_a(self, index, row):
                return index

        Partial(index="i", csv_support_path=self.csv_path).get_df(target_indices=[1, 2, 3])
        # Columns added later are empty for the rows that are not requested
        table = LiteralTable(index="i", csv_support_path=self.csv_path)
        table.get_df(target_indices=[1])
        loaded = table.load_saved_df()
        self.assertEqual(loaded["p"].isna().sum(), 2)
        self.assertEqual(loaded["d"].notna().sum(), 1)
        df = table.get_df(target_indices=[1, 2, 3])
        self.check_rows(df, [1, 2, 3])


class TestNumpyScalars(unittest.TestCase):
    """numpy scalars inside dict/list cells (e.g., enb's own sample_distribution) become Python scalars."""

    def test_round_trip_store_export_import(self):
        class T(enb.Table):
            @enb.tables.column_function(enb.tables.ColumnProperties("d", has_dict_values=True),
                                    enb.tables.ColumnProperties("l", has_iterable_values=True))
            def set_d(self, index, row):
                row["d"] = {np.uint16(index): np.float64(0.0065), np.int64(7): [np.float32(0.5), (np.bool_(True),)]}
                row["l"] = [np.int8(index), {np.uint8(3)}]

        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "persistence_T.csv")
            T(index="i", csv_support_path=path).get_df(target_indices=[1, 2])
            enb.tables._storage._open_stores.clear()  # pylint: disable=protected-access
            expected_d = {1: 0.0065, 7: [0.5, (True,)]}
            df = T(index="i", csv_support_path=path).get_df(target_indices=[1, 2])
            self.assertEqual(df["d"].iloc[0], expected_d)
            self.assertEqual(df["l"].iloc[1], [2, {3}])
            self.assertIs(type(list(df["d"].iloc[0])[0]), int)
            self.assertIs(type(df["d"].iloc[0][1]), float)
            T(index="i", csv_support_path=path).export_csv()
            exported = pd.read_csv(path, dtype=str)
            self.assertEqual(exported["d"].iloc[0], str(expected_d))
            shutil.rmtree(enb.tables.persistence_folder_of(path))
            enb.tables._storage._open_stores.clear()  # pylint: disable=protected-access
            again = T(index="i", csv_support_path=path).get_df(target_indices=[1, 2])
            self.assertEqual(list(again["d"]), list(df["d"]))

    def test_arrays_and_objects_still_fail(self):
        properties = enb.tables.ColumnProperties("d", has_dict_values=True)
        for value in ({"a": np.arange(3)}, {"a": object()}):
            with self.assertRaises(enb.tables._encoding.ColumnEncodingError):
                enb.tables._encoding.encode_cell(value, "d", properties)

    def test_sample_distribution_of_a_tiny_image(self):
        import enb  # pylint: disable=import-outside-toplevel
        with tempfile.TemporaryDirectory() as tmp:
            raw = os.path.join(tmp, "img-1x4x4_u8be.raw")
            enb.datasets.dump_array_bsq(array=(np.arange(16).reshape(4, 4, 1) % 3).astype(">u1"), file_or_path=raw)
            path = os.path.join(tmp, "persistence_ImageDistributionTable.csv")
            table = enb.datasets.ImageDistributionTable(csv_support_path=path)
            df = table.get_df(target_indices=[raw])
            distribution = df["sample_distribution"].iloc[0]
            self.assertAlmostEqual(sum(distribution.values()), 1)
            enb.tables._storage._open_stores.clear()  # pylint: disable=protected-access
            stored = enb.datasets.ImageDistributionTable(csv_support_path=path).load_saved_df()
            self.assertEqual(stored["sample_distribution"].iloc[0], distribution)
            self.assertTrue(all(type(k) is int and type(v) is float for k, v in stored["sample_distribution"].iloc[0].items()))


class TestWriteErrors(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.csv_path = make_path(self.tmp)
        enb.tables._storage._open_stores.clear()  # pylint: disable=protected-access

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def expect_error(self, table_class, *fragments):
        table = table_class(index="i", csv_support_path=self.csv_path)
        with self.assertRaises(Exception) as context:
            table.get_df(target_indices=[1])
        message = str(context.exception)
        if not isinstance(context.exception, enb.tables._encoding.ColumnEncodingError) and hasattr(context.exception, "exception_list"):
            message += " ".join(str(e) for e in context.exception.exception_list)
        for fragment in fragments:
            self.assertIn(fragment, message)
        self.assertFalse(os.path.exists(enb.tables.persistence_folder_of(self.csv_path)), "nothing is stored")

    def test_non_literal_in_dict_column(self):
        class T(enb.Table):
            @enb.tables.column_function(enb.tables.ColumnProperties("d", has_dict_values=True))
            def set_d(self, index, row):
                row["d"] = {"a": [1, object()]}

        self.expect_error(T, "'d'", "not a plain Python literal", "value['a'][1]")

    def test_object_with_non_literal_dict(self):
        class T(enb.Table):
            @enb.tables.column_function(enb.tables.ColumnProperties("o", object_class=BadCustom))
            def set_o(self, index, row):
                row["o"] = BadCustom(1, 2)

        self.expect_error(T, "'o'", "BadCustom", "value['b']")

    def test_object_of_another_class(self):
        class T(enb.Table):
            @enb.tables.column_function(enb.tables.ColumnProperties("o", object_class=Point))
            def set_o(self, index, row):
                row["o"] = Custom(1, 2)

        self.expect_error(T, "'o'", "not a Point")

    def test_has_object_values_is_not_supported(self):
        with self.assertRaises(ValueError) as context:
            enb.tables.ColumnProperties("o", has_object_values=True)
        self.assertIn("object_class", str(context.exception))

    def test_object_class_must_know_how_to_serialize(self):
        class Plain:
            pass

        with self.assertRaises(ValueError) as context:
            enb.tables.ColumnProperties("o", object_class=Plain)
        self.assertIn("to_dict", str(context.exception))
        with self.assertRaises(ValueError):
            enb.tables.ColumnProperties("o", object_class=Point, has_dict_values=True)


class TestNonPersistentColumns(unittest.TestCase):
    def test_not_stored_and_recomputed(self):
        calls_dir = tempfile.mkdtemp(prefix="enb_transient_calls_")
        self.addCleanup(shutil.rmtree, calls_dir, True)

        class T(enb.Table):
            def column_a(self, index, row):
                return index

            @enb.tables.column_function(enb.tables.ColumnProperties("transient", persistent=False))
            def set_t(self, index, row):
                # one file for each call: processes appending to the same file may lose writes on Windows
                with open(os.path.join(calls_dir, f"{index}_{os.getpid()}_{time.time_ns()}"), "w") as calls_file:
                    calls_file.write("x")
                row["transient"] = object()

        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "persistence_T.csv")
            df = T(index="i", csv_support_path=path).get_df(target_indices=[1, 2])
            self.assertEqual(len(df), 2)
            T(index="i", csv_support_path=path).export_csv()
            self.assertNotIn("transient", pd.read_csv(path).columns)
            df = T(index="i", csv_support_path=path).get_df(target_indices=[1, 2])
            self.assertEqual(len(os.listdir(calls_dir)), 4)
            self.assertEqual(len(df), 2)


class TestCostOfVerification(unittest.TestCase):
    def test_verify_all_flag(self):
        """VERIFY_ALL_OBJECTS rebuilds every object; by default only the first of each batch."""
        counter = []

        class Counting(Custom):
            @classmethod
            def from_dict(cls, d):
                counter.append(1)
                return super().from_dict(d)

        properties = enb.tables.ColumnProperties("c", object_class=Counting)
        series = pd.Series([Counting(i, i) for i in range(10)])
        enb.tables._encoding.encode_special_column(series, "c", properties)
        self.assertEqual(len(counter), 1)
        enb.tables._encoding.VERIFY_ALL_OBJECTS = True
        try:
            enb.tables._encoding.encode_special_column(series, "c", properties)
        finally:
            enb.tables._encoding.VERIFY_ALL_OBJECTS = False
        self.assertEqual(len(counter), 11)


if __name__ == "__main__":
    unittest.main()
