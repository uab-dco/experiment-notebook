#!/usr/bin/env python3
"""Write the frozen reference outputs of test_plot_batch.py into aanalysis_reference/<AnalyzerName>/{plots,analysis}.
They must be made with enb dev before the analyzer queue, whose analyzers draw with the previous renderer
(first made from commit 9ebc4e98; the current files were made from dev 4d2e9c9b):

    git worktree add --detach ~/tmp/enb-work/enb_devbase 4d2e9c9b
    cd <this test dir> && PYTHONPATH=~/tmp/enb-work/enb_devbase ./make_aanalysis_reference.py

The PNG/PDF and the last digits of some statistics depend on the installed matplotlib/scipy versions: after
upgrading them, make the reference again with the old code before comparing.

PNG and CSV/TeX files are stored as they are; for PDFs only the content streams matter (the info dictionary
carries the creation date), so a SHA-256 of the streams is stored (<name>.pdf.sha256).
"""
import glob
import hashlib
import os
import re
import shutil
import sys

import enb
from enb.config import options

import aanalysis_reference_cases as cases

HERE = os.path.dirname(os.path.abspath(__file__))


def pdf_streams_sha256(path):
    with open(path, "rb") as pdf_file:
        streams = re.findall(rb"stream\r?\n(.*?)endstream", pdf_file.read(), flags=re.S)
    return hashlib.sha256(b"\x00".join(streams)).hexdigest()


def main():
    options.cpu_limit = 4
    print(f"Using enb from {os.path.dirname(enb.__file__)}")
    df = cases.make_df()
    target = os.path.join(HERE, "aanalysis_reference")
    shutil.rmtree(target, ignore_errors=True)
    for name in cases.ANALYZER_NAMES:
        options.plot_dir = os.path.join(target, name, "plots")
        options.analysis_dir = os.path.join(target, name, "analysis")
        analyzer = getattr(enb.aanalysis, name)()
        for kwargs in cases.calls(name, df):
            analyzer.get_df(full_df=df, **kwargs)
        for pdf in glob.glob(os.path.join(options.plot_dir, "*.pdf")):
            with open(pdf + ".sha256", "w") as sha_file:
                sha_file.write(pdf_streams_sha256(pdf) + "\n")
            os.remove(pdf)
    print(f"Reference written to {target}")


if __name__ == "__main__":
    sys.exit(main())
