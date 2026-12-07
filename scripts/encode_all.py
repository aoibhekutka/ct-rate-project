#!/usr/bin/env python
"""Run CT-CHAT's encode_script.py on every CT-RATE volume, one volume at a time.

This keeps the CT-CHAT authors' preprocessing exactly as they wrote it: it only
calls their script once per volume with the right spacing (and, optionally,
slope/intercept) read from the CT-RATE metadata CSV.

Volumes that already have an embedding are skipped, so you can stop it
(Ctrl+C) and start it again later without redoing work.

Example (test on 3 volumes first):
    CUDA_VISIBLE_DEVICES=1 python encode_all.py \
        --metadata /workspace/data/<...>/validation_metadata.csv \
        --volumes  /workspace/data/<...>/valid_fixed \
        --work     /workspace/data/ctchat_work \
        --script   /workspace/src/CT-CHAT/llava/serve/encode_script.py \
        --limit 3
"""
import argparse
import ast
import csv
import subprocess
import sys
import time
from pathlib import Path


def first_number(value):
    """CT-RATE stores XYSpacing like '[0.75, 0.75]'; ZSpacing is a plain number."""
    text = str(value).strip()
    parsed = ast.literal_eval(text) if text.startswith("[") else float(text)
    if isinstance(parsed, (list, tuple)):
        return float(parsed[0])
    return float(parsed)


parser = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("--metadata", required=True, help="CT-RATE metadata CSV for these volumes")
parser.add_argument("--volumes", required=True, help="folder holding the .nii.gz volumes (searched recursively)")
parser.add_argument("--work", required=True,
                    help="working folder: must contain CT_CLIP_encoder/clip_visual_encoder.pth; "
                         "embeddings are written to <work>/embeddings/")
parser.add_argument("--script", required=True, help="path to CT-CHAT's llava/serve/encode_script.py")
parser.add_argument("--use-rescale", action="store_true",
                    help="pass RescaleSlope/RescaleIntercept from the CSV (only if the volumes are NOT already in HU)")
parser.add_argument("--limit", type=int, default=None, help="only encode this many volumes (for testing)")
args = parser.parse_args()

work = Path(args.work)
encoder = work / "CT_CLIP_encoder" / "clip_visual_encoder.pth"
if not encoder.exists():
    sys.exit(f"Encoder checkpoint not found: {encoder}")
out_dir = work / "embeddings"
out_dir.mkdir(parents=True, exist_ok=True)

volumes_on_disk = {f.name: f for f in Path(args.volumes).rglob("*.nii.gz")}
with open(args.metadata, newline="") as fh:
    rows = list(csv.DictReader(fh))

seen, todo, missing_on_disk = set(), [], 0
for row in rows:
    name = row["VolumeName"]
    if name in seen:
        continue
    seen.add(name)
    if name not in volumes_on_disk:
        missing_on_disk += 1
        continue
    # encode_script.py names its output after the file name up to the first "."
    if (out_dir / f"{name.split('.')[0]}.npz").exists():
        continue
    todo.append(row)

not_in_csv = len(set(volumes_on_disk) - seen)
if args.limit:
    todo = todo[:args.limit]

print(f"{len(volumes_on_disk)} volumes on disk | {not_in_csv} on disk but not in the CSV | "
      f"{missing_on_disk} in the CSV but not on disk | {len(todo)} to encode now", flush=True)

failures = []
consecutive_failures = 0
start = time.time()
for i, row in enumerate(todo, 1):
    name = row["VolumeName"]
    cmd = [sys.executable, args.script,
           "--path", str(volumes_on_disk[name]),
           "--xy_spacing", str(first_number(row["XYSpacing"])),
           "--z_spacing", str(first_number(row["ZSpacing"]))]
    if args.use_rescale:
        cmd += ["--slope", str(row["RescaleSlope"]), "--intercept", str(row["RescaleIntercept"])]

    # cwd=work so the script's relative paths (./CT_CLIP_encoder, ./embeddings) resolve here
    result = subprocess.run(cmd, cwd=work, capture_output=True, text=True)
    ok = result.returncode == 0 and (out_dir / f"{name.split('.')[0]}.npz").exists()
    if not ok:
        last_line = (result.stderr.strip().splitlines() or ["(no error message)"])[-1]
        failures.append((name, last_line))

    per_vol = (time.time() - start) / i
    hours_left = per_vol * (len(todo) - i) / 3600
    print(f"[{i}/{len(todo)}] {name}  {'ok' if ok else 'FAILED'}  "
          f"({per_vol:.1f} s/volume, ~{hours_left:.1f} h left)", flush=True)

    if ok:
        consecutive_failures = 0
    else:
        consecutive_failures += 1
        # show the end of the error right away instead of only at the end
        for line in (result.stderr.strip().splitlines() or ["(no error message)"])[-8:]:
            print(f"    | {line}", flush=True)
        if consecutive_failures >= 10:
            print("10 failures in a row: stopping so you can check the error above. "
                  "Fix it and rerun; finished volumes are skipped.", flush=True)
            break

if failures:
    fail_file = work / "encode_failures.csv"
    with open(fail_file, "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["VolumeName", "last_error_line"])
        writer.writerows(failures)
    print(f"{len(failures)} volumes failed; see {fail_file}")
else:
    print("All volumes encoded.")