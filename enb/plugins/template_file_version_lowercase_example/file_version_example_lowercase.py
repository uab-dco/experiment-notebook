#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Template and use example for the enb.datasets.FileVersionTable class.

Takes a set of *.txt files and performs a simplistic normalization.

The page data_curation.rst of the documentation shows this file.
"""
__author__ = "Miguel Hernández Cabronero <miguel.hernandez@uab.cat>"
__date__ = "26/10/2022"

import enb

# 1. Dataset: the input files
# The *.txt files in this folder, in any subfolder; the output folder has the same structure.
original_dir = "original_data"
version_dir = "versioned_data"

# 2. Tasks: none, each file is transformed once (by the method `version` of the table below)


# 3. Experiment: every task on every file, plus (optionally) columns of our own
class TextNormalizationTable(enb.datasets.FileVersionTable):
    dataset_files_extension = "txt"

    def version(self, input_path: str, output_path: str, row) -> None:
        with open(input_path, "r", encoding="utf-8") as input_file, \
                open(output_path, "w", encoding="utf-8") as output_file:
            contents = input_file.read()
            output_file.write("\n".join(l.lower().strip() for l in contents.splitlines()))


table = TextNormalizationTable(original_base_dir=original_dir, version_base_dir=version_dir)

# 4. Plots: declared, and drawn when the stage ends
# The table describes the versioned files, which are written to version_dir when the plots are drawn.
analysis = enb.Analysis(table)
analysis.plot(enb.analysis.Histogram("size_bytes"))
