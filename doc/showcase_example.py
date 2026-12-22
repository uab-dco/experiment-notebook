#!/usr/bin/env python3
"""A complete experiment: compress 60 images with five codecs and plot the results.

The page showcase.rst of the documentation shows this file, and `showcase_record.py` runs it for the terminal capture and
the figures of that page.
"""
import enb
from plugins import LZ77Huffman, LZMA, BZIP2   # installed with: enb install zip .

# 1. Dataset: the input files
data = enb.Dataset("datasets")

# 2. Tasks: what is applied to each file
codecs = [LZ77Huffman(), BZIP2()] + [LZMA(compression_level=l) for l in (1, 5, 9)]

# 3. Experiment: every task on every file, plus a column of our own
class MyExperiment(enb.compression.LosslessCompressionExperiment):
    def column_space_saving_percent(self, sample, row):
        return 100 * (1 - 1 / row["compression_ratio_dr"])

experiment = MyExperiment(codecs=codecs, dataset=data)

# 4. Plots: declared, and drawn when the stage ends
analysis = enb.Analysis(experiment)
analysis.plot(enb.analysis.Scatter("bpppc", "compression_time_seconds", group_by="task_label",
                                   show_individual_samples=False, legend_column_count=3))
analysis.plot(enb.analysis.Boxplot("space_saving_percent", group_by="task_label",
                                   show_individual_samples=True))
analysis.plot(enb.analysis.Line("size_bytes", "bpppc", group_by="task_label", baseline="LZMA level 5",
                                average_identical_x=True, legend_column_count=3))
analysis.plot(enb.analysis.MeanBars("bpppc", group_by="task_label"))
