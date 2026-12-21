#!/usr/bin/env python3
"""Example showing the basic workflow of the ``enb`` library in a simple Table subclass.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2020/09/13"

import enb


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


# Step 1: the samples (all the files below the folder)
data = enb.Dataset("data/wiki")

# Step 2: the table, computed for those samples
table = WikiTable(dataset=data)
result_df = table.get_df()

# Show part of the returned table for the documentation.
print(result_df[["index", "line_count"]])

# Step 3: the plots (enb draws them when the script ends)
analysis = enb.Analysis(table)
analysis.plot(enb.analysis.Histogram("line_count"))
analysis.plot(enb.analysis.Histogram("word_count", group_by="status", show_global=False))
analysis.plot(enb.analysis.Scatter("line_count", "word_count"))
