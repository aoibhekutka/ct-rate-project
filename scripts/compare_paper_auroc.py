#!/usr/bin/env python3
"""
Compare CT-CLIP's zero-shot AUROC per finding with the CT-RATE paper, computed two ways:

    all volumes   every reconstruction CT-CLIP scored (e.g. all 3,039 validation volumes)
    one per scan  only the lowest-numbered reconstruction of each scan (valid_<patient>_<scan>_1,
                  normally), i.e. the 1,564 scans the paper counts

The paper does not say which of the two its numbers were computed on; whichever column is
closer is a hint. AUROC does not depend on any threshold, so this needs nothing but the raw
CT-CLIP output.

Usage (inside the container, from the scripts folder):
    python compare_paper_auroc.py --results-dir /workspace/data/results/inference_zeroshot_full

Also writes auroc_vs_paper.csv into the results folder.
"""

import argparse
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

from ctclip_thresholds import PAPER_ZS_AUROC, PATHOLOGIES, load_results


def auroc(y, s):
    return roc_auc_score(y, s) if 0 < y.sum() < len(y) else np.nan


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--results-dir", required=True, help="folder with predicted_weights.npz etc.")
    a = ap.parse_args()

    loaded = load_results(a.results_dir)
    names, prob, labels = loaded[0], loaded[1], loaded[2]

    # one per scan: lowest reconstruction number of each patient_scan
    parsed = [re.match(r"^(.*)_(\d+)$", n) for n in names]
    if not all(parsed):
        sys.exit("Could not read reconstruction numbers from the volume names.")
    df = pd.DataFrame({"i": range(len(names)),
                       "scan": [m.group(1) for m in parsed],
                       "recon": [int(m.group(2)) for m in parsed]})
    keep = df.sort_values(["scan", "recon"]).groupby("scan").head(1)["i"].to_numpy()
    one = np.zeros(len(names), dtype=bool)
    one[keep] = True

    rows = []
    for j, f in enumerate(PATHOLOGIES[:prob.shape[1]]):
        y, s = labels[:, j], prob[:, j]
        rows.append({"finding": f,
                     "positives (all)": int(y.sum()),
                     "AUROC all volumes": auroc(y, s),
                     "positives (one/scan)": int(y[one].sum()),
                     "AUROC one per scan": auroc(y[one], s[one]),
                     "AUROC paper": PAPER_ZS_AUROC.get(f, np.nan)})
    t = pd.DataFrame(rows)
    t["diff all - paper"] = t["AUROC all volumes"] - t["AUROC paper"]
    t["diff one - paper"] = t["AUROC one per scan"] - t["AUROC paper"]

    print(f"\n{len(names)} volumes in total; {one.sum()} scans when keeping one reconstruction each\n")
    show = t.copy()
    for c in show.columns:
        if c.startswith(("AUROC", "diff")):
            show[c] = show[c].map(lambda v: "" if pd.isna(v) else f"{v:+.2f}" if c.startswith("diff")
                                  else f"{v:.2f}")
    print(show.to_string(index=False))

    m = t[["AUROC all volumes", "AUROC one per scan", "AUROC paper"]].mean()
    mad = t[["diff all - paper", "diff one - paper"]].abs().mean()
    print(f"\nmean AUROC     all volumes {m.iloc[0]:.3f}   one per scan {m.iloc[1]:.3f}   "
          f"paper {m.iloc[2]:.3f}")
    print(f"mean |diff|    all volumes {mad.iloc[0]:.3f}   one per scan {mad.iloc[1]:.3f}")

    rd = Path(a.results_dir)
    out = (rd.parent if rd.is_file() else rd) / "auroc_vs_paper.csv"
    t.round(4).to_csv(out, index=False)
    print(f"\nwrote {out}")


if __name__ == "__main__":
    main()