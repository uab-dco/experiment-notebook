#!/usr/bin/env python3
"""Example showing the basic workflow of the ``enb`` library in a simple Table subclass.

The page basic_workflow.rst of the documentation shows this file.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2020/09/13"

import enb

# 1. Dataset: the input files
# Each sample is the text of a Wikipedia article: all the files below the folder.
data = enb.Dataset("data/wiki")

# 2. Tasks: what is applied to each file
# None: this table has no parameters to compare, each file is one row.

# 3. Experiment: every task on every file, plus (optionally) columns of our own
# A plain table: one row per file, and one column per method.
class WikiTable(enb.Table):
    # Methods that start with column_ are automatically recognized as such.
    # They just need to return the intended value.
    def column_line_count(self, file_path: str, row):
        with open(file_path, encoding="utf-8", mode="r") as input_file:
            return sum(1 for line in input_file)

    # More information about a column can be provided
    # Several column names and/or enb.tables.ColumnProperties instances
    # can also be passed as *args to the decorator to define multiple columns
    @enb.tables.column_function(
        enb.tables.ColumnProperties(name="word_count", label="Word count", plot_min=0),
        "status")
    def set_word_count(self, file_path: str, row) -> None:
        with open(file_path, mode="r", encoding="utf-8") as input_file:
            contents = input_file.read()
            row["word_count"] = len(contents.split())
            row["status"] = "dead" if "death_place" in contents.lower() else "alive"


table = WikiTable(dataset=data)

# 4. Plots: declared, and drawn when the stage ends
# Each plot is written, with the table behind it, under output/<name of this script>/.
analysis = enb.Analysis(table)
analysis.plot(enb.analysis.Histogram("line_count"))
analysis.plot(enb.analysis.Histogram("word_count", group_by="status", show_global=False))
analysis.plot(enb.analysis.Scatter("line_count", "word_count"))
