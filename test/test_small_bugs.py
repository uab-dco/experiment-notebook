#!/usr/bin/env python3
"""Regression tests for a batch of small bugs in several modules.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/11"

import argparse
import os
import pathlib
import tempfile
import unittest
from unittest import mock

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

import enb
import enb.atable
import enb.compression.png
import enb.config.singleton_cli as singleton_cli
import enb.isets
import enb.plotdata
import enb.plugin.plugin
import enb.sets
from enb.config import options


class TestReportConfiguration(unittest.TestCase):
    def test_report_configuration_returns_the_report(self):
        report = enb.config.report_configuration()
        self.assertIn("Logging status:", report)
        self.assertIn("priority", report)


class TestMakeOnDarwin(unittest.TestCase):
    def test_linux_makefile_is_used_on_darwin_without_a_specific_one(self):
        class Probe(enb.plugin.plugin.PluginMake):
            name = "probe"

        with tempfile.TemporaryDirectory() as directory:
            with open(os.path.join(directory, "Makefile.linux"), "w", encoding="utf-8") as makefile:
                makefile.write("all:\n\ttouch built\n")
            with mock.patch("platform.system", return_value="Darwin"), \
                    mock.patch.object(enb.plugin.plugin.Plugin, "build"), \
                    mock.patch.object(enb.logger, "warn"):
                Probe.build(installation_dir=directory)
            self.assertTrue(os.path.exists(os.path.join(directory, "built")))


class TestOptionDefinitions(unittest.TestCase):
    @staticmethod
    def options_class():
        class Probe(singleton_cli.SingletonCLI):
            _name_to_group = {}
            _alias_to_name = {}
            _name_to_setter = {}
            _argparser = argparse.ArgumentParser()

        return Probe

    def test_a_group_can_be_given_the_same_description_twice(self):
        cls = self.options_class()

        @cls.property(group_name="G", group_description="Described", default=1)
        def first_probe(self, value):
            pass

        @cls.property(group_name="G", group_description="Described", default=1)
        def second_probe(self, value):
            pass

        self.assertEqual(cls._name_to_group["G"].description, "Described")
        with self.assertRaises(AssertionError):
            @cls.property(group_name="G", group_description="Another one", default=1)
            def third_probe(self, value):
                pass

    def test_invalid_method_of_a_property_class_is_reported(self):
        cls = self.options_class()
        with self.assertRaisesRegex(SyntaxError, "property_class"):
            @singleton_cli.property_class(cls)
            class Invalid:
                def too_many(self, a, b):
                    pass


class TestReturningSetFunction(unittest.TestCase):
    def test_returned_value_is_warned_about_and_the_row_is_kept(self):
        """enb.logger.info.name raised AttributeError, so the column failed."""

        class T(enb.atable.ATable):
            def column_a(self, index, row):
                return 1

        def set_b(self, index, row):
            row["b"] = 2
            return "ignored"

        table = T(persist=False)
        table._was_get_df_called = True
        old_level = enb.logger.selected_log_level
        enb.logger.selected_log_level = enb.logger.level_info
        try:
            with mock.patch.object(enb.logger, "warn") as warn:
                row = table.compute_one_row(filtered_df=pd.DataFrame(), index="x", loc="('x',)",
                                            column_fun_tuples=[("b", set_b)], overwrite=False)
        finally:
            enb.logger.selected_log_level = old_level
        self.assertNotIsInstance(row, Exception)
        self.assertEqual(row["b"], 2)
        warn.assert_called_once()


class CopyVersionTable(enb.sets.FileVersionTable):
    def version(self, input_path, output_path, row):
        with open(input_path, "rb") as input_file, open(output_path, "wb") as output_file:
            output_file.write(input_file.read())


class TestVersionTableArguments(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = os.path.realpath(self.tmp.name)
        self.dataset_dir = os.path.join(base, "dataset")
        self.version_dir = os.path.join(base, "versioned")
        os.makedirs(self.dataset_dir)
        for name in ("a.raw", "b.raw", "c.raw"):
            with open(os.path.join(self.dataset_dir, name), "wb") as output_file:
                output_file.write(b"abc")
        self.old = options.persistence_dir, options.base_dataset_dir
        options.persistence_dir = os.path.join(base, "persistence")
        options.base_dataset_dir = self.dataset_dir

    def tearDown(self):
        options.persistence_dir, options.base_dataset_dir = self.old
        self.tmp.cleanup()

    def table(self):
        return CopyVersionTable(version_base_dir=self.version_dir, original_base_dir=self.dataset_dir)

    def test_fill_false_versions_nothing(self):
        table = self.table()
        df = table.get_df(fill=False)
        self.assertEqual(len(df), 0)
        self.assertEqual(os.listdir(self.version_dir), [])

    def test_fill_accepts_a_chunk_size(self):
        table = self.table()
        table.fill(chunk_size=2)
        self.assertEqual(sorted(os.listdir(self.version_dir)), ["a.raw", "b.raw", "c.raw"])
        self.assertEqual(len(table.get_df(fill=False)), 3)


class TestPlotData(unittest.TestCase):
    def tearDown(self):
        plt.close("all")

    def test_shift_x_moves_the_x_values(self):
        data = enb.plotdata.LineData(x_values=[1, 2], y_values=[10, 20])
        data.shift_x(5)
        self.assertEqual(list(data.x_values), [6, 7])
        self.assertEqual(list(data.y_values), [10, 20])

    def test_line_renders_without_axes(self):
        plt.figure()
        enb.plotdata.LineData(x_values=[1, 2], y_values=[3, 4]).render()
        self.assertEqual(len(plt.gca().lines), 1)

    def test_horizontal_band_renders_without_axes(self):
        plt.figure()
        enb.plotdata.HorizontalBand(x_values=[1, 2], y_values=[3, 4], pos_height_values=[1, 1],
                                    neg_height_values=[1, 1]).render()
        self.assertGreater(len(plt.gca().collections), 0)

    def test_error_lines_accept_none_sizes(self):
        data = enb.plotdata.ErrorLines(x_values=[1], y_values=[2], err_neg_values=[1], err_pos_values=[1],
                                       cap_size=None, line_width=None)
        plt.figure()
        data.render()


class TestPngDataType(unittest.TestCase):
    def test_unsupported_data_type_raises_value_error(self):
        """A string was raised, which is a TypeError."""
        with mock.patch("imageio.v2.imread", return_value=np.zeros((2, 2), dtype=np.float32)):
            with self.assertRaisesRegex(ValueError, "Invalid data type"):
                enb.compression.png.png_to_raw("in.png", "out.raw")


class TestDumpArrayPathLike(unittest.TestCase):
    def test_parent_folders_are_created_for_path_objects(self):
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "a" / "b" / "x.raw"
            enb.isets.dump_array_bsq(np.zeros((2, 3, 1), dtype=np.uint8), path)
            self.assertEqual(path.stat().st_size, 6)


if __name__ == '__main__':
    unittest.main()
