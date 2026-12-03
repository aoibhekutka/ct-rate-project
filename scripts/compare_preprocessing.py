#!/usr/bin/env python3
"""
Which way of preparing the valid_fixed files reproduces what CT-CLIP sees from the original files?

For every volume that exists in BOTH folders (e.g. your 10-case download in dataset/valid and the
same names in valid_fixed), this script:
  1. prints how each file is stored (shape, voxel size in the header, header scaling, value range)
     next to what the metadata CSV says,
  2. prepares the ORIGINAL file exactly as CT-CLIP does (the reference),
  3. prepares the FIXED file with each variant in ctclip_preprocess.py, plus every flip/transpose
     of the best variant, and measures how far each is from the reference (mean |difference| in HU),
  4. saves a picture per volume: the reference slice, each variant, and the difference.

A variant that reproduces the reference gives a difference of a few HU at most (resampling noise).
Hundreds of HU means a wrong intensity conversion; a large difference that a flip removes means the
fixed files are oriented differently.

Usage (inside the container, from the scripts folder):
    python compare_preprocessing.py \
        --v1-folder    /workspace/data/dataset/valid \
        --fixed-folder /workspace/data/hf/dataset/valid_fixed \
        --meta         /workspace/data/metadata/validation_metadata.csv \
        --out          /workspace/src/results/preprocessing_check
"""

import argparse
import itertools
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import nibabel as nib
import numpy as np
import pandas as pd

from ctclip_preprocess import VARIANTS, csv_params, prepare

WINDOW = (-1350, 150)       # lung window, HU


def find_pairs(v1_folder, fixed_folder):
    v1 = {p.name: p for p in Path(v1_folder).glob("*/*/*.nii.gz")}
    fx = {p.name: p for p in Path(fixed_folder).glob("*/*/*.nii.gz")} if len(v1) else {}
    if not fx:
        # fall back to looking each one up directly (faster than listing 3,039 files)
        for name in v1:
            parts = name.replace(".nii.gz", "").split("_")
            p = Path(fixed_folder) / "_".join(parts[:2]) / "_".join(parts[:3]) / name
            if p.exists():
                fx[name] = p
    names = sorted(set(v1) & set(fx))
    return [(n, v1[n], fx[n]) for n in names]


def describe(tag, nii, arr):
    slope, inter = nii.header.get_slope_inter()
    z = tuple(round(float(v), 4) for v in nii.header.get_zooms()[:3])
    return (f"  {tag:12s} shape {tuple(arr.shape)}  header voxel size {z}  header scale "
            f"{slope}/{inter}  stored dtype {nii.header.get_data_dtype()}  values: min {arr.min():.0f}"
            f"  median {np.median(arr):.0f}  max {arr.max():.0f}")


def mad_hu(a, b):
    """Mean |difference| in HU over voxels where either volume has data (not padding)."""
    m = (a > -0.999) | (b > -0.999)
    return float(np.abs(a[m] - b[m]).mean() * 1000) if m.any() else float("nan")


def orientations(x):
    """All 16 combinations of flipping each axis and swapping the two in-plane axes."""
    for swap in (False, True):
        y = x.transpose(0, 2, 1) if swap else x
        for fz, fx, fy in itertools.product((False, True), repeat=3):
            v = y
            if fz: v = v[::-1]
            if fx: v = v[:, ::-1]
            if fy: v = v[:, :, ::-1]
            name = " + ".join([s for s, on in (("swap x/y", swap), ("flip z", fz),
                                                ("flip x", fx), ("flip y", fy)) if on]) or "as is"
            yield name, v


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--v1-folder", default="/workspace/data/dataset/valid")
    ap.add_argument("--fixed-folder", default="/workspace/data/hf/dataset/valid_fixed")
    ap.add_argument("--meta", default="/workspace/data/metadata/validation_metadata.csv")
    ap.add_argument("--out", default="/workspace/src/results/preprocessing_check")
    ap.add_argument("--max", type=int, default=10, help="compare at most this many volumes")
    a = ap.parse_args()

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    meta = pd.read_csv(a.meta).set_index("VolumeName")
    pairs = find_pairs(a.v1_folder, a.fixed_folder)[: a.max]
    if not pairs:
        raise SystemExit("No volume name exists in both folders - check the two paths.")
    print(f"{len(pairs)} volumes found in both folders\n")

    rows = []
    for name, p1, p2 in pairs:
        row = meta.loc[name]
        slope, inter, xy, z = csv_params(row)
        n1, n2 = nib.load(str(p1)), nib.load(str(p2))
        a1, a2 = n1.get_fdata(), n2.get_fdata()
        print(name)
        print(f"  CSV          RescaleSlope {slope}  RescaleIntercept {inter}  XYSpacing {xy}  ZSpacing {z}")
        print(describe("original", n1, a1))
        print(describe("fixed", n2, a2))

        ref = prepare(a1, row, n1.header.get_zooms(), "original")
        res = {}
        for v in VARIANTS:
            res[v] = prepare(a2, row, n2.header.get_zooms(), v)
        scores = {v: mad_hu(ref, res[v]) for v in VARIANTS}
        best = min(scores, key=scores.get)

        # does a flip/transpose of the best variant match better? (compared on every 4th voxel)
        sub = (slice(None, None, 4),) * 3
        orient = sorted(((mad_hu(ref[sub], np.ascontiguousarray(o)[sub]), n)
                         for n, o in orientations(res[best])), key=lambda t: t[0])
        o_mad, o_name = orient[0]

        for v in VARIANTS:
            print(f"    variant {v:16s} mean |difference| vs original: {scores[v]:8.1f} HU")
        if o_name != "as is":
            print(f"    best orientation for '{best}': {o_name}  ({o_mad:.1f} HU on a subsample)")
        print()
        rows.append({"volume": name, **{f"{v} (HU)": round(scores[v], 1) for v in VARIANTS},
                     "best variant": best, "best orientation": o_name,
                     "best orientation (HU)": round(o_mad, 1)})

        # picture: reference, each variant, difference of the best one
        k = int(np.argmax(((ref > -0.99) & (ref < -0.4)).sum(axis=(1, 2))))   # slice with most lung
        fig, ax = plt.subplots(1, len(VARIANTS) + 2, figsize=(3 * (len(VARIANTS) + 2), 3.4))
        panels = [("original (reference)", ref[k])] + [(f"fixed: {v}\n{scores[v]:.0f} HU", res[v][k])
                                                       for v in VARIANTS]
        for axi, (t, img) in zip(ax, panels):
            axi.imshow(img.T * 1000, cmap="gray", vmin=WINDOW[0], vmax=WINDOW[1])
            axi.set_title(t, fontsize=9)
            axi.axis("off")
        d = (res[best][k] - ref[k]).T * 1000
        im = ax[-1].imshow(d, cmap="RdBu_r", vmin=-300, vmax=300)
        ax[-1].set_title(f"difference: {best} − reference", fontsize=9)
        ax[-1].axis("off")
        fig.colorbar(im, ax=ax[-1], fraction=0.046, label="HU")
        fig.suptitle(f"{name}   (slice {k} of 240, lung window)", fontsize=10, y=0.99)
        fig.tight_layout(rect=(0, 0, 1, 0.9))
        fig.savefig(out / f"{name.replace('.nii.gz', '')}_preprocessing.png", dpi=110)
        plt.close(fig)

    t = pd.DataFrame(rows)
    t.to_csv(out / "preprocessing_comparison.csv", index=False)
    print("Mean |difference| vs the original files, averaged over volumes (HU):")
    for v in VARIANTS:
        print(f"  {v:16s} {t[f'{v} (HU)'].mean():8.1f}")
    print(f"\nwrote {out / 'preprocessing_comparison.csv'} and one picture per volume in {out}")


if __name__ == "__main__":
    main()