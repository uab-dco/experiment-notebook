#!/usr/bin/env python3
"""Benchmark of where render() reduces requests: python3 bench_plot_share.py {one,heavy} {main,workers,auto}.
Cases: a one-plot get_df call, and 24 requests on a table with 60 columns and a heavy custom summarizer."""
import os, sys, time, shutil, functools
import numpy as np, pandas as pd
import enb
from enb.config import options
options.cpu_limit = 4
A = enb.analysis
case = sys.argv[1]
mode = {"main": True, "workers": False, "auto": None}[sys.argv[2]] if len(sys.argv) > 2 else None
out = os.path.expanduser(f"~/tmp/claude-enb/plot_bench/share_out_{case}")
shutil.rmtree(out, ignore_errors=True)
options.plot_dir = out + "/plots"; options.analysis_dir = out + "/analysis"
rng = np.random.default_rng(0)
n = 1673 * 16
df = pd.DataFrame({f"m{i:02d}": rng.normal(i, 1 + i % 5, n) for i in range(60)})
df["group"] = [f"g{i % 16}" for i in range(n)]
df["text"] = ["file_%06d.raw" % i for i in range(n)]

class HeavySummary(A.ScalarNumericSummary):
    """Adds an expensive per-group statistic: bootstrap confidence interval of the mean."""
    def __init__(self, analyzer, full_df, target_columns, reference_group, group_by, include_all_group):
        super().__init__(analyzer, full_df, target_columns, reference_group, group_by, include_all_group)
        for c in target_columns:
            self.add_column_function(self, fun=functools.partial(self.set_boot, column_selection=c),
                                     column_properties=enb.tables.ColumnProperties(name=f"{c}_boot_lo"))
            self.add_column_function(self, fun=functools.partial(self.set_boot, column_selection=c),
                                     column_properties=enb.tables.ColumnProperties(name=f"{c}_boot_hi"))
        self.move_render_columns_back()
    def set_boot(self, *args, **kwargs):
        _self, group_label, row = args
        c = kwargs["column_selection"]
        v = _self.label_to_df[group_label][c].values
        r = np.random.default_rng(1)
        means = np.array([r.choice(v, len(v)).mean() for _ in range(300)])
        row[f"{c}_boot_lo"], row[f"{c}_boot_hi"] = np.percentile(means, [2.5, 97.5])

class HeavyAnalyzer(A.ScalarNumericAnalyzer):
    def build_summary_atable(self, full_df, target_columns, reference_group, group_by, include_all_group, **kw):
        return HeavySummary(self, full_df, target_columns, reference_group, group_by, include_all_group)

t0 = time.perf_counter()
if case == "one":
    an = A.ScalarNumericAnalyzer(); an.serial_summary = mode
    an.get_df(full_df=df, target_columns=["m01"], group_by="group", selected_render_modes=["hbar"])
elif case == "heavy":
    a = HeavyAnalyzer(); a.serial_summary = mode
    reqs = [a.plan(full_df=df, target_columns=[f"m{i:02d}"], group_by="group", selected_render_modes=["boxplot"])
            for i in range(24)]
    t1 = time.perf_counter()
    a.render()
    split = {}
    for r in reqs:
        for k, v in getattr(r, 'timings', {}).items(): split[k] = split.get(k, 0) + v
    print("SPLIT (sum over requests, s):", {k: round(v, 2) for k, v in split.items()})
print(f"CASE {case} {sys.argv[2] if len(sys.argv)>2 else ''}: total {time.perf_counter()-t0:.2f} s", f"(plan {t1-t0:.2f})" if case == "heavy" else "")
