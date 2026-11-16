"""Dataframe and analyzer calls shared by test_plot_batch.py and make_aanalysis_reference.py, which writes the frozen
reference outputs (aanalysis_reference/) with the code of enb dev before the analyzer queue existed."""
import numpy as np
import pandas as pd

import enb


def make_df(n_files=40, n_codecs=4):
    rng = np.random.default_rng(1)
    rows = []
    for c in range(n_codecs):
        for i in range(n_files):
            rows.append(dict(file=f"f{i:03d}", codec=f"codec{c}", family=f"fam{c // 2}", corpus=f"corp{i % 3}",
                             rate=2 + c + rng.uniform(0, 1), psnr=40 + 2 * c + rng.normal(),
                             ratio=rng.uniform(1, 3), x=rng.uniform(0, 10), y=rng.uniform(0, 5),
                             d=dict(a=rng.uniform(0, 1), b=rng.uniform(1, 2), c=rng.uniform(2, 3))))
    return pd.DataFrame(rows)


def column_to_properties(df):
    cp = {c: enb.atable.ColumnProperties(c, label=c) for c in df.columns}
    cp["d"] = enb.atable.ColumnProperties("d", label="d", has_dict_values=True)
    return cp


def calls(analyzer_name, df):
    """Keyword arguments of the get_df call(s) that every analyzer class is checked with."""
    cp = column_to_properties(df)
    return {
        "ScalarNumericAnalyzer": [dict(target_columns=["rate", "ratio"], group_by="corpus", column_to_properties=cp)],
        "TwoNumericAnalyzer": [dict(target_columns=[("rate", "psnr")], group_by="codec", column_to_properties=cp)],
        "ScalarNumeric2DAnalyzer": [dict(target_columns=[("x", "y", "rate")], column_to_properties=cp)],
        "ScalarNumericJointAnalyzer": [dict(target_columns=[("corpus", "codec", "rate")], column_to_properties=cp)],
        "DictNumericAnalyzer": [dict(target_columns=["d"], group_by="corpus", column_to_properties=cp,
                                     key_to_x=dict(a=1, b=2, c=3))],
    }[analyzer_name]


ANALYZER_NAMES = ["ScalarNumericAnalyzer", "TwoNumericAnalyzer", "ScalarNumeric2DAnalyzer",
                  "ScalarNumericJointAnalyzer", "DictNumericAnalyzer"]
