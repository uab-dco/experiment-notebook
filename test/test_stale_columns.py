#!/usr/bin/env python3
"""A warning when stored values of a column were computed by different code than the current column function."""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import test_all
import enb
from enb.config import options

options.cpu_limit = 2

recorded_warnings = []


def record_warning(msg, **kwargs):
    recorded_warnings.append(msg)


def v1():
    class V(enb.Table):
        def column_x(self, sample, row):
            return sample + 1
    return V


def v1_reformatted():
    class V(enb.Table):
        # a comment that does not change the code

        def column_x(self, sample, row):

            return (sample
                    + 1)
    return V


def v2():
    class V(enb.Table):
        def column_x(self, sample, row):
            return sample + 1000
    return V


def v1_with_y():
    class V(enb.Table):
        def column_x(self, sample, row):
            return sample + 1
        def column_y(self, sample, row):
            return -sample
    return V


def other_v():
    """Another class with the same name: it shares the store."""
    class V(enb.Table):
        def column_x(self, sample, row):
            return sample * 7
    return V


def pair_v1():
    class P(enb.Table):
        @enb.tables.column_function("a", "b")
        def set_ab(self, sample, row):
            row["a"] = sample
            row["b"] = -sample
    return P


def pair_v2():
    class P(enb.Table):
        @enb.tables.column_function("a", "b")
        def set_ab(self, sample, row):
            row["a"] = sample + 5
            row["b"] = -sample
    return P


class Base(enb.Table):
    def column_x(self, sample, row):
        return sample + 1


def redefined_v1():
    class R(Base):
        @enb.tables.redefines_column
        def column_x(self, sample, row):
            return sample + 100
    return R


def redefined_v2():
    class R(Base):
        @enb.tables.redefines_column
        def column_x(self, sample, row):
            return sample + 200
    return R


class TestSourceThatCannotBeRead(unittest.TestCase):
    def test_a_source_that_cannot_be_read_gives_no_fingerprint_instead_of_an_error(self):
        """A stage file edited while it runs makes inspect fail (e.g., tokenize.TokenError) when the rows end: the
        results must be saved all the same."""
        import tokenize  # pylint: disable=import-outside-toplevel
        for error in (tokenize.TokenError("EOF in multi-line string", (3, 0)), SyntaxError("x"), OSError("x"),
                      IndentationError("x"), RuntimeError("x")):
            with mock.patch("inspect.getsource", side_effect=error):
                self.assertIsNone(enb.tables._fingerprints.function_fingerprint(lambda: 1))
        self.assertIsNotNone(enb.tables._fingerprints.function_fingerprint(Base.column_x))


class TestNoWarningWhenChecking(unittest.TestCase):
    def test_a_table_that_is_not_used_does_not_warn_under_enb_check_but_does_otherwise(self):
        for checking, warns in (("1", False), (None, True)):
            environment = {"ENB_CHECK": checking} if checking else {}
            with mock.patch.dict(os.environ, environment), mock.patch.object(enb.logger, "warn") as warn:
                if not checking:
                    os.environ.pop("ENB_CHECK", None)
                enb.tables.Table(index="i").__del__()
            self.assertEqual(warns, warn.called, checking)


class TestStaleColumns(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="test_stale_columns_")
        self.saved = options.persistence_dir
        options.persistence_dir = self.tmp

    def tearDown(self):
        options.persistence_dir = self.saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    @staticmethod
    def run_table(cls, **kwargs):
        recorded_warnings.clear()
        with mock.patch.object(enb.logger, "warn", record_warning):
            table = cls(dataset=range(3))
            df = table.get_df(**kwargs)
        return table, df, [w for w in recorded_warnings if "different code" in w]

    @staticmethod
    def store_of(table):
        return enb.tables._storage.get_store(table.persistence_folder, table.private_index_column)

    def test_unchanged_code_does_not_warn_and_records_fingerprint(self):
        table, _, warnings = self.run_table(v1())
        self.assertEqual(warnings, [])
        self.assertEqual(list(self.store_of(table).fingerprints), ["x"])
        _, _, warnings = self.run_table(v1())
        self.assertEqual(warnings, [])

    def test_blank_lines_comments_and_spacing_do_not_matter(self):
        self.assertEqual(self.run_table(v1())[2], [])
        _, df, warnings = self.run_table(v1_reformatted())
        self.assertEqual(warnings, [])
        self.assertEqual(list(df["x"]), [1, 2, 3])

    def test_changed_code_warns_once_naming_column_and_option(self):
        self.run_table(v1())
        _, df, warnings = self.run_table(v2())
        self.assertEqual(list(df["x"]), [1, 2, 3])  # stale values are used, as before
        self.assertEqual(len(warnings), 1)
        for part in ("V", "'x'", "-f", "--overwrite"):
            self.assertIn(part, warnings[0])
        # the same table again in this run: no second warning
        self.assertEqual(self.run_table(v2())[2], [])

    def test_changed_code_with_the_same_class_name_warns(self):
        self.run_table(v1())
        self.assertEqual(len(self.run_table(other_v())[2]), 1)

    def test_overwrite_computes_again_and_the_warning_goes_away(self):
        self.run_table(v1())
        _, df, warnings = self.run_table(v2(), overwrite=True)
        self.assertEqual(warnings, [])
        self.assertEqual(list(df["x"]), [1000, 1001, 1002])
        self.assertEqual(self.run_table(v2())[2], [])

    def test_column_added_later_does_not_warn(self):
        self.run_table(v1())
        table, df, warnings = self.run_table(v1_with_y())
        self.assertEqual(warnings, [])
        self.assertEqual(list(df["y"]), [0, -1, -2])
        self.assertEqual(sorted(self.store_of(table).fingerprints), ["x", "y"])

    def test_store_without_fingerprints_does_not_warn(self):
        table, _, _ = self.run_table(v1())
        manifest_path = self.store_of(table).manifest_path
        with open(manifest_path, encoding="utf-8") as manifest_file:
            manifest = json.load(manifest_file)
        del manifest["fingerprints"]
        with open(manifest_path, "w", encoding="utf-8") as manifest_file:
            json.dump(manifest, manifest_file)
        enb.tables._storage.forget_store(table.persistence_folder)
        _, df, warnings = self.run_table(v2())
        self.assertEqual(warnings, [])
        self.assertEqual(list(df["x"]), [1, 2, 3])
        self.assertEqual(self.store_of(table).fingerprints, {})
        # columns computed from then on get a fingerprint, the old ones do not
        table, _, warnings = self.run_table(v1_with_y())
        self.assertEqual(warnings, [])
        self.assertEqual(list(self.store_of(table).fingerprints), ["y"])

    def test_function_with_several_columns(self):
        table, _, _ = self.run_table(pair_v1())
        fingerprints = self.store_of(table).fingerprints
        self.assertEqual(sorted(fingerprints), ["a", "b"])
        self.assertEqual(fingerprints["a"], fingerprints["b"])
        warnings = self.run_table(pair_v2())[2]
        self.assertEqual(len(warnings), 1)
        self.assertIn("'a'", warnings[0])
        self.assertIn("'b'", warnings[0])

    def test_inherited_and_redefined_columns(self):
        inherited = enb.tables._fingerprints.column_fingerprints(redefined_v1(), ["x"])
        base = enb.tables._fingerprints.column_fingerprints(Base, ["x"])
        self.assertNotEqual(inherited, base)

        class Child(Base):
            pass

        self.assertEqual(enb.tables._fingerprints.column_fingerprints(Child, ["x"]), base)
        self.assertEqual(self.run_table(redefined_v1())[2], [])
        self.assertEqual(self.run_table(redefined_v1())[2], [])
        self.assertEqual(len(self.run_table(redefined_v2())[2]), 1)


if __name__ == '__main__':
    unittest.main()
