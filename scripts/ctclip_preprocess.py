"""
CT-CLIP's volume preparation, with switchable variants for the original (v1) and fixed (v2)
CT-RATE files.

CT-CLIP (data_inference_nii.py) prepares every volume like this:
    1. value * RescaleSlope + RescaleIntercept      (both from the metadata CSV)  -> HU
    2. clip to [-1000, 1000] HU
    3. resample to 0.75 x 0.75 x 1.5 mm, using XYSpacing / ZSpacing from the metadata CSV
    4. divide by 1000, centre-crop / pad (pad value -1) to 480 x 480 x 240

Variants (which steps take their numbers from where):

    original         rescale from CSV,   spacing from CSV      (CT-CLIP as released)
    hu               no rescale,         spacing from CSV      (file values are already HU)
    hu_header        no rescale,         spacing from header   (file values are HU, header spacing)
    original_header  rescale from CSV,   spacing from header

Note: nibabel's get_fdata() always applies the scale stored in the NIfTI header itself
(scl_slope / scl_inter), exactly as CT-CLIP's own code does. "No rescale" means the CSV's
RescaleSlope / RescaleIntercept are not applied on top of that.

To make CT-CLIP use a variant, add two lines to run_zero_shot_ctrate.py BEFORE CTClipInference(...)
is created:

    from ctclip_preprocess import install
    install("hu")
"""

import re

import numpy as np

VARIANTS = ("original", "hu", "hu_header", "original_header")
TARGET_SPACING = (1.5, 0.75, 0.75)          # (z, x, y) in mm
TARGET_SHAPE = (480, 480, 240)              # (x, y, z) before the final permute


def _floats(s):
    return [float(x) for x in re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", str(s))]


def csv_params(meta_row):
    return (float(meta_row["RescaleSlope"]), float(meta_row["RescaleIntercept"]),
            _floats(meta_row["XYSpacing"])[0], float(meta_row["ZSpacing"]))


def prepare(img, meta_row, header_zooms, variant="original"):
    """
    img          array from nib.load(path).get_fdata(), shape (x, y, z)
    meta_row     the volume's row from the metadata CSV
    header_zooms nib.load(path).header.get_zooms()[:3]
    Returns a float32 numpy array (240, 480, 480) in CT-CLIP units (HU / 1000), identical to
    what CT-CLIP's nii_img_to_tensor produces for the "original" variant.
    """
    if variant not in VARIANTS:
        raise ValueError(f"variant must be one of {VARIANTS}")
    slope, intercept, xy, z = csv_params(meta_row)
    if variant.endswith("header"):
        zx, zy, zz = (float(v) for v in header_zooms[:3])
        xy, z = zx, zz
        if abs(zx - zy) > 1e-3:
            print(f"  note: header x/y spacing differ ({zx:.4f} vs {zy:.4f}); using x")
    if variant.startswith("original"):
        img = slope * img + intercept
    img = np.clip(img, -1000, 1000).transpose(2, 0, 1)          # (z, x, y)

    cur = (z, xy, xy)
    new_shape = [int(img.shape[i] * cur[i] / TARGET_SPACING[i]) for i in range(3)]
    try:
        import torch
        import torch.nn.functional as F
        t = torch.tensor(img)[None, None]
        img = F.interpolate(t, size=new_shape, mode="trilinear", align_corners=False)[0, 0].numpy()
    except ImportError:                                          # test environments only
        from scipy.ndimage import zoom
        img = zoom(img, [n / o for n, o in zip(new_shape, img.shape)], order=1,
                   grid_mode=True, mode="grid-constant", cval=-1000)
    img = (img.transpose(1, 2, 0) / 1000).astype(np.float32)    # (x, y, z)

    out = np.full(TARGET_SHAPE, -1.0, dtype=np.float32)
    src, dst = [], []
    for n, d in zip(img.shape, TARGET_SHAPE):
        s0 = max((n - d) // 2, 0)
        s1 = min(s0 + d, n)
        k = s1 - s0
        d0 = (d - k) // 2
        src.append(slice(s0, s1))
        dst.append(slice(d0, d0 + k))
    out[tuple(dst)] = img[tuple(src)]
    return out.transpose(2, 0, 1)                                # (z, x, y)


def install(variant):
    """Make CT-CLIP's dataset prepare volumes with this variant. Call before CTClipInference."""
    import nibabel as nib
    import torch
    from data_inference_nii import CTReportDatasetinfer

    if variant not in VARIANTS:
        raise ValueError(f"variant must be one of {VARIANTS}")

    def nii_img_to_tensor(self, path, df):
        nii = nib.load(str(path))
        row = df[df["VolumeName"] == str(path).split("/")[-1]].iloc[0]
        arr = prepare(nii.get_fdata(), row, nii.header.get_zooms(), variant)
        return torch.tensor(arr).unsqueeze(0)                    # (1, 240, 480, 480)

    CTReportDatasetinfer.nii_img_to_tensor = nii_img_to_tensor
    print(f"[ctclip_preprocess] CT-CLIP will prepare volumes with variant '{variant}'")