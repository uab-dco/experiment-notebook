#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Template and use example for the enb.datasets.FileVersionTable class.

Takes a set of *.txt files and performs a simplistic normalization.
"""
__author__ = "Miguel Hernández Cabronero <miguel.hernandez@uab.cat>"
__date__ = "26/10/2022"

import enb


class TextNormalizationTable(enb.datasets.FileVersionTable):
    dataset_files_extension = "txt"

    def version(self, input_path: str, output_path: str, row) -> None:
        with open(input_path, "r", encoding="utf-8") as input_file, \
                open(output_path, "w", encoding="utf-8") as output_file:
            contents = input_file.read()
            output_file.write("\n".join(l.lower().strip() for l in contents.splitlines()))


if __name__ == '__main__':
    tnt = TextNormalizationTable(original_base_dir="original_data", version_base_dir="versioned_data",
                                 csv_support_path="")
    tnt.get_df()