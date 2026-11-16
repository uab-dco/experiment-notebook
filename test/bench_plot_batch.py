#!/usr/bin/env python3
"""Benchmark of the analyzer queue: the same 24 plots (7 analyzer requests on a 1,673 files x 16 codecs table)
with the legacy renderer, with one get_df call per request, and queued with add() + analyze_all().
Usage: bench_plot_batch.py {legacy,get_df,queue} [attrs]
where attrs is a dict literal of analyzer attributes, e.g. '{"serial_summary": False}'. Writes into ./bench_out_<mode>.
Run it capped in memory and under the machine-wide lock; it uses at most 4 workers (set below)."""
import os, sys, time, shutil
import numpy as np, pandas as pd
import enb
from enb.config import options
A = enb.aanalysis
options.cpu_limit = 4

def make_df(n_files=1673, n_codecs=16, seed=0):
    rng = np.random.default_rng(seed)
    corpora = ["AVIRIS", "CRISM", "Landsat", "M3", "Hyperion", "IASI", "MODIS", "Vegetation"]
    files = [f"/data/{corpora[i % len(corpora)]}/img_{i:05d}.raw" for i in range(n_files)]
    rows = []
    base = rng.uniform(2, 9, n_files)
    for c in range(n_codecs):
        fam = f"Family{c // 4}"
        bpp = base * (0.6 + 0.03 * c) + rng.normal(0, 0.2, n_files)
        rows.append(pd.DataFrame(dict(
            file_path=files, task_name=f"codec{c:02d}", family_label=fam,
            corpus=[corpora[i % len(corpora)] for i in range(n_files)],
            bpppc=np.abs(bpp), compression_ratio=16 / np.abs(bpp),
            compression_time_seconds=rng.gamma(2, 0.5 * (c + 1), n_files),
            psnr=rng.normal(40 + c, 3, n_files))))
    return pd.concat(rows, ignore_index=True)
def workload(df):
    cp = {c: enb.atable.ColumnProperties(c, label=c) for c in df.columns}
    S, T = "ScalarNumericAnalyzer", "TwoNumericAnalyzer"
    cols = ["bpppc", "compression_ratio", "compression_time_seconds"]
    w = []
    w.append((S, dict(target_columns=cols, group_by="corpus")))
    w.append((S, dict(target_columns=cols, group_by="task_name", selected_render_modes=["boxplot", "hbar"])))
    w.append((T, dict(target_columns=[("bpppc", "psnr")], group_by="task_name")))
    w.append((T, dict(target_columns=[("bpppc", "psnr"), ("compression_ratio", "psnr")], group_by="family_label")))
    for c in cols:
        w.append((S, dict(target_columns=[c], group_by="family_label", selected_render_modes=["boxplot"])))
    for _, kw in w:
        kw["column_to_properties"] = cp
    return w

mode = sys.argv[1]
df = make_df()
out = f"bench_out_{mode}"
shutil.rmtree(out, ignore_errors=True)
options.plot_dir = out + "/plots"; options.analysis_dir = out + "/analysis"
w = workload(df)
extra = eval(sys.argv[2]) if len(sys.argv) > 2 else {}  # analyzer attributes, e.g. {"serial_summary": False}


def make(cls):
    analyzer = getattr(A, cls)()
    if mode == "legacy":
        analyzer.legacy_render = True
        analyzer.serial_summary = False
    for k, v in extra.items():
        setattr(analyzer, k, v)
    return analyzer


t0 = time.perf_counter()
if mode == "queue":
    # One analyzer per class; every request is queued and all figures are drawn in one parallel batch
    analyzers = {}
    for cls, kw in w:
        analyzers.setdefault(cls, make(cls)).add(full_df=df, **kw)
    print(f"  queued {sum(len(a._queue) for a in analyzers.values())} requests in {time.perf_counter() - t0:.2f} s")
    A.analyze_all(list(analyzers.values()))
else:
    for cls, kw in w:
        t = time.perf_counter()
        make(cls).get_df(full_df=df, **kw)
        print(f"  {cls[:12]} {str(kw['target_columns'])[:44]:44s} {kw['group_by']:12s} {time.perf_counter() - t:6.2f} s")
print(f"MODE {mode} {extra}: {time.perf_counter() - t0:.2f} s total; {len(os.listdir(out + '/plots'))} plot files, "
      f"{len(os.listdir(out + '/analysis'))} analysis files")
