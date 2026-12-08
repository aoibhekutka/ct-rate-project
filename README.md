Research project using the CT-RATE chest CT dataset.

## Container

Built from the lab's recon-dev image. To start:

'''bash
docker compose -f docker-compose-ctrate.yml up -d
docker exec -it aoibhe-ct-rate bash
'''

## Data

CT-RATE lives at '/data/ct-rate' on AXIS03, mounted into the
container at '/workspace/data'. Not tracked in git.

Note: the original NIfTI files have an identity affine with no
spacing or orientation information. This is fixed in the 'valid_fixed' /
'train_fixed' folders from the Hugging Face repo. However, affine doesn't
matter for CT-CLIP usage; the non-fixed data is fine. 

## Layout

- 'docker-compose-ctrate.yml' — container definition


## Downloading the CT-RATE data

CT-RATE is hosted on Hugging Face at [ibrahimhamamci/CT-RATE](https://huggingface.co/datasets/ibrahimhamamci/CT-RATE). We only use the **validation split** and only download what we need: the three CSV files, the CT-CLIP weights, and a chosen set of CT volumes.

All commands below are run **inside the container**, where the data drive `/data/ct-rate` on AXIS03 is mounted as `/workspace/data`.

### 1. One-time setup: account, access and token

1. Create a free account at [huggingface.co](https://huggingface.co).
2. Open the [CT-RATE dataset page](https://huggingface.co/datasets/ibrahimhamamci/CT-RATE) while logged in, fill in the short form (name, institution, email) and agree to the terms. The dataset is gated, so downloads fail until this is approved.
3. Create an access token: profile picture → **Settings → Access Tokens → Create new token**, type **Read**. The name doesn't matter.
4. Log in from the container and paste the token when asked:

   ```bash
   hf auth login
   ```

   (Older versions of `huggingface_hub` use `huggingface-cli login` instead.) The token is stored in your home folder inside the container. **Never put the token in a script or commit it to this repo.**

5. Turn off Hugging Face's newer "Xet" download backend, which fails on AXIS03 with a `CAS Client Error`. Add this to `~/.bashrc` so it's always set:

   ```bash
   echo 'export HF_HUB_DISABLE_XET=1' >> ~/.bashrc
   source ~/.bashrc
   ```

### 2. Download the CSV files

These are small and describe every validation volume: scan metadata (spacing, HU rescale, scanner, age and sex), the 18 abnormality labels, and the radiology reports.

```bash
hf download ibrahimhamamci/CT-RATE --repo-type dataset --local-dir /workspace/data \
    dataset/metadata/validation_metadata.csv \
    dataset/multi_abnormality_labels/valid_predicted_labels.csv \
    dataset/radiology_text_reports/validation_reports.csv

# move them up one level, to where our scripts look for them
mv /workspace/data/dataset/metadata \
   /workspace/data/dataset/multi_abnormality_labels \
   /workspace/data/dataset/radiology_text_reports  /workspace/data/
```

### 3. Download the CT-CLIP weights

```bash
hf download ibrahimhamamci/CT-RATE --repo-type dataset --local-dir /workspace/data \
    models/CT-CLIP-Related/CT-CLIP_v2.pt
```

### 4. Download CT volumes with `select_cohort.py`

`scripts/select_cohort.py` uses the metadata and label CSVs to choose volumes, writes the list to a manifest (a CSV of the chosen volumes), and downloads only those files. There are two ways to use it: **(A) the whole validation set**, or **(B) a selected cohort**.

Some background: the validation split has **1,304 patients, 1,564 scans and 3,039 volumes**. Most scans were saved as more than one reconstruction (`_1`, `_2`, ...) of the same scan. The CT-RATE paper reports its validation results per scan (1,564), so we download **one reconstruction per scan**, choosing `_1` when it exists.

Every command below is run from the scripts folder:

```bash
cd /workspace/src/scripts
```

Without `--download`, any of these commands only prints what it would pick and writes the manifest, so you can check before downloading. If a download stops partway, re-run the same command; files already downloaded are skipped.

#### A. All validation scans (1,564)

```bash
python select_cohort.py --all \
    --metadata /workspace/data/metadata/validation_metadata.csv \
    --labels   /workspace/data/multi_abnormality_labels/valid_predicted_labels.csv \
    -o cohort_all.csv --download --out-dir /workspace/data
```

This is a large download that runs for a long time, so:

- **Check free space first** with `df -h /workspace/data`. The script prints each file's size as it goes; after the first few, multiply the typical size by 1,564 to estimate the total.
- **Run it in the background so it survives a disconnect.** If VS Code or your SSH session drops, a command running in the terminal is killed. Instead start it like this, then follow the log:

  ```bash
  nohup python select_cohort.py --all \
      --metadata /workspace/data/metadata/validation_metadata.csv \
      --labels   /workspace/data/multi_abnormality_labels/valid_predicted_labels.csv \
      -o cohort_all.csv --download --out-dir /workspace/data \
      > download_all.log 2>&1 &

  tail -f download_all.log      # Ctrl+C stops watching; the download keeps going
  ```

  At the end the log says `downloaded N/1564` and lists any failures. Re-run the same command to retry them.

#### B. A selected cohort

```bash
python select_cohort.py \
    --metadata /workspace/data/metadata/validation_metadata.csv \
    --labels   /workspace/data/multi_abnormality_labels/valid_predicted_labels.csv \
    -o cohort.csv --download --out-dir /workspace/data
```

With no other options this picks the **default 10-volume cohort**. For each of lung nodule, emphysema, bronchiectasis and pulmonary fibrotic sequela, it takes one male and one female scan where that is the *only* positive finding. It then adds one healthy male and one healthy female scan (no positive findings).

To choose differently, add one of these:

| Option | What it selects |
|---|---|
| `--criteria my_cohort.json` | your own criteria. Run `python select_cohort.py --write-example-criteria my_cohort.json` first to get a template (the default cohort) to edit. Criteria can require or exclude findings, cap the number of findings, and filter by sex, age or scanner manufacturer |
| `--random N --seed S` | N randomly chosen patients, every scan of theirs, one reconstruction each. The same seed always gives the same patients |

**Note:** the repo also has a `valid_fixed` folder. We use `valid` (the default), because CT-CLIP reads voxel spacing from the metadata CSV, which is what its code expects.

### Resulting layout

```
/data/ct-rate/                          (= /workspace/data in the container)
├── metadata/validation_metadata.csv
├── multi_abnormality_labels/valid_predicted_labels.csv
├── radiology_text_reports/validation_reports.csv
├── models/CT-CLIP-Related/CT-CLIP_v2.pt
└── dataset/valid/
    └── valid_74/                       patient
        └── valid_74_a/                 scan
            └── valid_74_a_1.nii.gz     volume (reconstruction 1)
```

`scripts/run_zero_shot_ctrate.py` reads from exactly these paths.


## Running CT-CLIP from start to finish

This runs CT-CLIP zero-shot on the CT-RATE validation volumes, checks the result against the paper, chooses a threshold for each of the 18 findings, and sorts every volume into positive / negative per finding. It assumes the data has been downloaded as in **Downloading the CT-RATE data** above.

```
valid_fixed volumes ──► run_zero_shot_ctrate.py ──► scores (0–1) per volume per finding
  (prepared with ctclip_preprocess.py, "hu")             │
                                     compare_paper_auroc.py     ──► AUROC vs the CT-RATE paper
                                     ctclip_thresholds.py fit   ──► one threshold per finding + performance
                                     ctclip_thresholds.py apply ──► positive / negative per volume per finding
```

### 1. Start the container and set up the environment

On AXIS03 (outside the container):

```bash
cd ~/ct-rate-project
docker compose -f docker-compose-ctrate.yml up -d     # start it (skip if already running)
docker exec -it ct-rate-project bash                  # open a shell inside it
```

Inside the container:

```bash
source /workspace/home/venv/bin/activate
export PYTHONPATH=/workspace/src/CT-CLIP/scripts:$PYTHONPATH
```

The `PYTHONPATH` line is needed every time the container restarts, unless it is in `~/.bashrc`. Check that the GPU is visible (it should print `True`):

```bash
python -c "import torch; print(torch.cuda.is_available())"
```

If `nvidia-smi` inside the container fails with `Failed to initialize NVML: Unknown Error`, the container has lost access to the GPU, which can happen after system changes on the host. Restart it from AXIS03 with `docker restart ct-rate-project`, after checking that nothing important is running inside it.

### 2. Check the volumes are all there

```bash
find /workspace/data/hf/dataset/valid_fixed -name "*.nii.gz" | wc -l
```

For the full validation set this should be **3039**. CT-CLIP runs on *every* `.nii.gz` file in `data_folder`, so any extra files will be included too.

### 3. Run CT-CLIP (scores)

The settings are at the bottom of `scripts/run_zero_shot_ctrate.py`:

```python
from ctclip_preprocess import install
install("hu")          # valid_fixed files are already in HU: don't apply the CSV rescale again

inference = CTClipInference(
    clip,
    data_folder    = '/workspace/data/hf/dataset/valid_fixed',
    reports_file   = '/workspace/data/hf/dataset/radiology_text_reports/validation_reports.csv',
    meta_file      = '/workspace/data/hf/dataset/metadata/validation_metadata.csv',
    labels         = '/workspace/data/hf/dataset/multi_abnormality_labels/valid_predicted_labels.csv',
    results_folder = '/workspace/data/results/inference_zeroshot_valid_fixed/',
)
```

- **Use a new `results_folder` for each run,** so earlier results aren't overwritten.
- **`install(...)` must come before `CTClipInference(...)`.** See **How volumes are prepared** below for what it does and which variant to use.

Run it in the background, so it keeps going if VS Code or SSH disconnects:

```bash
cd /workspace/src/scripts
nohup python run_zero_shot_ctrate.py > zeroshot_valid_fixed.log 2>&1 &
head -8 zeroshot_valid_fixed.log      # should show: CT-CLIP will prepare volumes with variant 'hu'
tail -f zeroshot_valid_fixed.log      # Ctrl+C stops watching; the run keeps going
```

On 3,039 volumes this takes about 1.5–2 hours. **Results are written only at the very end**, so a run that is stopped or killed partway (for example by a container or machine restart) saves nothing and has to start again. The many `test all pooling` lines in the log are a print statement in CT-CLIP's own code and are harmless; `grep -c "test all pooling" zeroshot_valid_fixed.log` gives a rough count of volumes done.

It has finished when the log ends with `Inference complete` and the results folder contains:

| File | What it is |
|---|---|
| `predicted_weights.npz` | CT-CLIP's score (0–1) for each volume × finding |
| `labels_weights.npz` | CT-RATE's reference labels (1 = present in the report), same order |
| `accessions.txt` | the volume names, in the same row order |
| `aurocs.xlsx` | AUROC per finding, computed by CT-CLIP's own code |

### 4. Compare with the paper

```bash
python compare_paper_auroc.py --results-dir /workspace/data/results/inference_zeroshot_valid_fixed
```

This prints each finding's AUROC computed two ways: on **all volumes** (3,039), and on **one reconstruction per scan** (the 1,564 scans the paper counts). It shows them next to the CT-RATE paper's zero-shot values (Extended Data Fig. 3; mean 0.73), and saves the table as `auroc_vs_paper.csv` in the results folder. AUROC doesn't depend on any threshold, so this is the cleanest check that the pipeline reproduces the paper.

### 5. Fit thresholds (and measure performance)

A score isn't a yes/no answer until it's compared to a threshold. `ctclip_thresholds.py fit` chooses one threshold per finding:

```bash
python ctclip_thresholds.py fit \
    --results-dir /workspace/data/results/inference_zeroshot_valid_fixed \
    --out-dir     /workspace/src/results/thresholds_valid_fixed
```

What it does:
- Splits the volumes **by patient** into a calibration set (10% of patients) and an evaluation set (the other 90%). Splitting by patient keeps all of one patient's scans and reconstructions on the same side.
- On the calibration set only, picks each finding's threshold at the point on the ROC curve closest to the top-left corner. This is the rule the CT-RATE paper describes (thresholds chosen on 10% of the validation set). A volume is **positive if its score ≥ the threshold**.
- Applies those thresholds to the evaluation set and measures performance there. Because the evaluation volumes weren't used to choose the thresholds, these numbers are fair.

| Output | What it is |
|---|---|
| `thresholds.csv` | one threshold per finding. **This is the file you reuse** |
| `metrics_eval.csv` | per finding on the evaluation set: AUROC (vs the paper's value), sensitivity, specificity, precision, F1, accuracy, TP/FP/TN/FN, bootstrap standard deviations |
| `calls_eval.csv`, `scores_eval.csv` | positive/negative calls and raw scores for the evaluation volumes, with labels |
| `split.csv` | which volumes were calibration vs evaluation |
| `run_info.json` | settings, counts and date |

Options: `--calib-frac 0.2` for a 20% calibration set, `--seed N` for a different random split. The same seed always gives the same split.

### 6. Sort every volume into positive / negative

Apply the thresholds to **all** volumes:

```bash
python ctclip_thresholds.py apply \
    --results-dir /workspace/data/results/inference_zeroshot_valid_fixed \
    --thresholds  /workspace/src/results/thresholds_valid_fixed/thresholds.csv \
    --out-dir     /workspace/src/results/calls_valid_fixed
```

`calls_valid_fixed/calls.csv` has one row per volume and one column per finding: **1 = called positive, 0 = called negative**. The `(label)` columns next to them are CT-RATE's reference labels. `scores.csv` has the raw scores.

For example, to list every volume called positive for lung nodule:

```bash
python -c "import pandas as pd; c = pd.read_csv('/workspace/src/results/calls_valid_fixed/calls.csv'); \
print(c.loc[c['Lung nodule'] == 1, 'volume'].to_string(index=False))"
```

**Performance numbers:** `apply` also writes `metrics.csv`, but it includes the calibration volumes the thresholds were fitted on, so it's slightly optimistic. Report performance from `metrics_eval.csv` (step 5).

`apply` also works on new data: run CT-CLIP on another dataset (step 3 with a new `data_folder` and `results_folder`) and apply the **same** `thresholds.csv`. Thresholds are only valid for the same checkpoint, prompts and preprocessing.

### How volumes are prepared (`ctclip_preprocess.py`)

CT-CLIP turns every volume into the same form before scoring it:
1. Convert to Hounsfield units: `value × RescaleSlope + RescaleIntercept`, both from the metadata CSV.
2. Clip to −1000…1000 HU.
3. Resample to 0.75 × 0.75 × 1.5 mm, using the voxel spacing from the metadata CSV.
4. Divide by 1000, and crop or pad to 480 × 480 × 240.

Step 1 is written for the original `valid` files. The `valid_fixed` files are **already in HU**, so CT-CLIP's unmodified code converts them twice. Every value drops by about 1,024 HU, and after clipping, lungs, fluid and soft tissue all become −1000, the same as air. Only dense material (calcium, bone, metal) survives. Run that way, CT-CLIP's mean AUROC was 0.58 instead of the paper's 0.73. Lung and fluid findings were near chance; calcification and medical material kept some signal.

`scripts/ctclip_preprocess.py` is a copy of CT-CLIP's preparation code with switches. `install(variant)` makes CT-CLIP use it for the rest of the run. CT-CLIP's own files are not edited: the `CT-CLIP/` folder is a separate clone that this repo doesn't track.

| Variant | HU conversion (step 1) | Voxel spacing (step 3) from | Use for |
|---|---|---|---|
| `original` | CSV slope/intercept | CSV | original `valid` files (same as CT-CLIP unmodified) |
| `hu` | none: values already HU | CSV | **`valid_fixed` files (what we use)** |
| `hu_header` | none | the file's own header | experiment |
| `original_header` | CSV slope/intercept | the file's own header | experiment |

**How `hu` was verified:**
1. `scripts/compare_preprocessing.py` prepares volumes that exist in both versions: the original file the original way, and the fixed file with each variant. It reports the mean difference in HU, and saves side-by-side pictures. For 10 volumes, `hu` gave a **0 HU difference**, while CT-CLIP's unmodified preparation was hundreds of HU off.
2. CT-CLIP's scores on those 10 fixed volumes matched a run on the original files.
3. On all 3,039 volumes, AUROC matches the paper.

To repeat the check:

```bash
python compare_preprocessing.py \
    --v1-folder    /workspace/data/dataset/valid \
    --fixed-folder /workspace/data/hf/dataset/valid_fixed \
    --meta         /workspace/data/hf/dataset/metadata/validation_metadata.csv \
    --out          /workspace/src/results/preprocessing_check
```

This needs a few volumes downloaded from the original `valid` folder as well (`select_cohort.py` with `--folder valid`).

### Where everything ends up

| Location | Contents |
|---|---|
| `/workspace/data/results/inference_zeroshot_valid_fixed/` | raw CT-CLIP scores (step 3) and `auroc_vs_paper.csv` (step 4) |
| `/workspace/src/results/thresholds_valid_fixed/` | thresholds and performance (step 5) |
| `/workspace/src/results/calls_valid_fixed/` | positive/negative calls for every volume (step 6) |

`/workspace/src/results/` is inside this repo, so thresholds and calls can be committed; the large raw results under `/workspace/data` are not.


## CT-CHAT

CT-CHAT ([repo](https://github.com/ibrahimethemhamamci/CT-CHAT)) is the vision-language chat model from the CT-RATE paper. It combines CT-CLIP's image encoder with a large language model (here Llama 3.1 8B) and can generate radiology reports or answer questions about a chest CT. This project uses it for **inference only** on the CT-RATE validation set (`valid_fixed`, 3,035 volumes).

**Status:**
- [x] environment set up
- [x] weights downloaded
- [x] all 3,035 validation volumes encoded
- [x] batch inference tested on 2 volumes
- [x] full batch run
- [ ] scoring

### Overview of the pipeline

```
.nii.gz volume ─► CT-CLIP image encoder ─► patch embeddings (.npz) ─► projector + Llama 3.1 8B (with CT-CHAT LoRA) ─► text
                  (clip_visual_encoder.pth)  (1, 24, 24, 24, 512)       (non_lora_trainables.bin + adapter + base model)
```

1. **Encode** (once per volume): CT-CLIP's image encoder turns each scan into a 24×24×24 grid of patch features, 512 numbers per patch, saved as `.npz`. These are taken **before** CT-CLIP's latent projection, so the single-vector embeddings from the CT-CLIP zero-shot run can't be reused.
2. **Generate**: the projector converts the patch features into "visual tokens", which go into Llama at the position of the `<image>` placeholder in the prompt. Llama, with CT-CHAT's LoRA weights merged in, writes the answer.

### Hardware

- AXIS03 (shared machine): 2× NVIDIA RTX 4090, 24 GB each. Other users run jobs on both cards, so check free memory before starting anything:
  `nvidia-smi --query-gpu=index,memory.used,memory.total --format=csv`
- Only the 8B model fits (70B would need about 140 GB).
- Memory needed: CT-CHAT 8B in fp16 needs about 17 GB on one card (about 9 GB with `--load-8bit`, about 6 GB with `--load-4bit`). The CT-CLIP encoder needs about 7.7 GB.
- `CUDA_VISIBLE_DEVICES=N` chooses the card. Inside the program that card is renumbered `0`, so an error saying "GPU 0" may refer to physical GPU 1.

### Environment

CT-CHAT pins package versions that conflict with the CT-CLIP setup, so it has its own virtual environment. There's no conda in the container, so it's a `venv`.

- Location: `/workspace/home/envs/ctchat` (inside `/workspace`, so it survives container rebuilds)
- Python: **3.10.12** (the container's Python). The CT-CHAT README asks for 3.12, but everything installs and runs on 3.10.
- Use it: `source /workspace/home/envs/ctchat/bin/activate`, or call `/workspace/home/envs/ctchat/bin/python` directly (the commands below use `PY=/workspace/home/envs/ctchat/bin/python`)
- CT-CLIP's environment (`/workspace/home/venv`) is separate and unchanged.

**NumPy must stay at 1.26.4.** Installing current versions of `gradio`/`bitsandbytes`/`accelerate` silently upgraded NumPy to 2.x. That broke `scikit-learn==1.2.2` ("numpy.dtype size changed... Expected 96 from C header, got 88"). `ctchat_constraints.txt` pins NumPy, so **every `pip install` in this environment should include `-c /workspace/src/ctchat_constraints.txt`**.

Install:

```bash
python3 -m venv /workspace/home/envs/ctchat
PY=/workspace/home/envs/ctchat/bin/python
$PY -m pip install --upgrade pip
$PY -m pip install torch==2.4.0 torchvision==0.19.0 --index-url https://download.pytorch.org/whl/cu124
$PY -m pip install transformers==4.44.0 scipy==1.14.0 scikit-learn==1.2.2 pandas==2.2.2 numpy==1.26.4 \
    accelerate peft sentencepiece gradio nibabel huggingface_hub einops einops-exts bitsandbytes \
    -c /workspace/src/ctchat_constraints.txt
$PY -m pip install "opencv-python<5" -c /workspace/src/ctchat_constraints.txt   # 5.x requires NumPy 2
cd /workspace/src/CT-CLIP/transformer_maskgit && $PY -m pip install -e .
cd /workspace/src/CT-CLIP/CT_CLIP && $PY -m pip install -e .
$PY -m pip check    # should print "No broken requirements found."
```

- `einops-exts` isn't in CT-CHAT's README but is needed (by the projector, `coca_attentional_pooler.py`).
- **Not needed for inference** (imported only by training code or unused servers): `deepspeed`, `flash_attn`, `xformers`, `sglang`, `s2wrapper`.
- Exact installed versions: `ctchat_requirements.txt` (`$PY -m pip freeze`).

### Code

- `CT-CHAT/`: the official repo as a git submodule (commit `33c9b973bf1babb3b79b5ffd8ae45948e758a3f2`), plus local fixes in `patches/ctchat_fixes.patch` (below)
- `scripts/encode_all.py`: batch encoding wrapper (see Encoding)
- `scripts/ctchat_batch.py`: batch inference (see Inference)
- `scripts/prompts.json`: the prompts used for inference

**Fixes made to CT-CHAT's code.** The repo doesn't run as published. After cloning the submodule, apply them with `git -C CT-CHAT apply ../patches/ctchat_fixes.patch`:

1. `llava/model/multimodal_encoder/builder.py`: broken import. It imports `CLIPVisionTower` from `.ct_clip`, which doesn't exist. The class is in `clip_encoder.py`, so `from .ct_clip import CLIPVisionTower` was changed to `from .clip_encoder import CLIPVisionTower`.
2. `llava/model/builder.py` (LoRA branch of `load_pretrained_model`): vocabulary size mismatch. The loader adds `<pad>` and resizes the model's embeddings (128,257), then adds the 4 answer-type tokens to the tokenizer **without** resizing again. CT-CHAT's saved weights have 128,261 rows, so loading fails with `size mismatch for model.embed_tokens.weight`. Fix: added `model.resize_token_embeddings(len(tokenizer))` directly after the four `tokenizer.add_tokens(...)` lines.

**Other setup the code needs:**

- **Model folder name.** LLaVA's loader picks the model type from the folder name: it needs both `llava` and `lora` in the name to build the vision-language model. Under its original name (`llama_3.1_8b`) it silently loads text-only Llama, which can't see the scan (log shows only "Loading LoRA weights / Merging weights / Convert to FP16"), and `generate()` fails with "model_kwargs are not used by the model: ['images', 'image_sizes']". So the adapter folder is symlinked:
  ```bash
  ln -s /workspace/data/models/CT-CHAT/llama_3.1_8b /workspace/data/models/CT-CHAT/llava-llama3.1-8b-lora
  ```
  Always use the `llava-llama3.1-8b-lora` path. A correct load prints "Loading LLaVA from base model... / Loading additional LLaVA weights... / Loading LoRA weights... / Merging LoRA weights...".
- **Chat page example file.** `gradio_web_server.py` expects `llava/serve/examples/example_ct.nii.gz`, which isn't in the repo. A validation scan is symlinked there:
  ```bash
  mkdir -p CT-CHAT/llava/serve/examples
  ln -s /workspace/data/hf/dataset/valid_fixed/valid_1/valid_1_a/valid_1_a_1.nii.gz CT-CHAT/llava/serve/examples/example_ct.nii.gz
  ```

**Known quirks (not fixed):**
- The short-answer token is misspelled `<short_answe>` in CT-CHAT's code and tokenizer, so it doesn't match the `<short_answer>` used in the training questions. Short-answer mode is not used here.
- CT-CHAT's `config.json` has `model_type: "llava_lama"` (typo). This only causes a harmless warning.
- `llava/serve/send_validation.sh` is the authors' SLURM job script (2× A100 80 GB). It isn't used here.

### Model weights

All stored under `/workspace/data/models/` (outside the repo).

| What | Source | Local path |
|---|---|---|
| CT-CHAT LoRA adapter, projector and tokenizer (Llama 3.1 8B) | CT-RATE HF dataset repo, `models/CT-CHAT/llama_3.1_8b/` (training checkpoint folder `global_step*/` excluded), about 1.7 GB | `/workspace/data/models/CT-CHAT/llama_3.1_8b/` (use via the symlink `llava-llama3.1-8b-lora`) |
| Base LLM | `meta-llama/Meta-Llama-3.1-8B-Instruct` (named in the adapter's `adapter_config.json`; now listed on HF as `meta-llama/Llama-3.1-8B-Instruct`). Gated: accept Meta's license on HF. `original/` excluded. About 16 GB. | `/workspace/data/models/llama-3.1-8b/` |
| CT-CLIP image encoder only | Extracted from the CT-CLIP checkpoint used for zero-shot (`CT-CLIP_v2.pt`): keys starting with `visual_transformer.`, prefix removed | `/workspace/data/ctchat_work/CT_CLIP_encoder/clip_visual_encoder.pth` |
| VQA validation questions | CT-RATE HF dataset repo, `dataset/vqa/valid_vqa.json` (used to choose the prompt wording) | `/workspace/data/hf/dataset/vqa/valid_vqa.json` |

```bash
hf download ibrahimhamamci/CT-RATE --repo-type dataset \
  --include "models/CT-CHAT/llama_3.1_8b/*" --exclude "models/CT-CHAT/llama_3.1_8b/global_step*/*" \
  --local-dir /workspace/data
hf download meta-llama/Llama-3.1-8B-Instruct --exclude "original/*" --local-dir /workspace/data/models/llama-3.1-8b
$PY -c "from huggingface_hub import hf_hub_download; print(hf_hub_download('ibrahimhamamci/CT-RATE', \
  'dataset/vqa/valid_vqa.json', repo_type='dataset', local_dir='/workspace/data/hf'))"
```

Encoder extraction:

```python
import torch
sd = torch.load("<CT-CLIP checkpoint>.pt", map_location="cpu")
sd = sd.get("state_dict", sd)
sd = {k.removeprefix("module."): v for k, v in sd.items()}
vis = {k[len("visual_transformer."):]: v for k, v in sd.items() if k.startswith("visual_transformer.")}
torch.save(vis, "/workspace/data/ctchat_work/CT_CLIP_encoder/clip_visual_encoder.pth")
```

### Encoding (done: 3,035 validation volumes)

`encode_script.py` (unmodified) does the following for each volume:
- clip to [-1000, 1000] HU
- resample to 0.75 × 0.75 × 1.5 mm
- crop or pad to 480 × 480 × 240
- scale to [-1, 1]
- run the CT-CLIP image encoder and save the patch tokens

`scripts/encode_all.py` runs it for every volume:
- passes each volume's `XYSpacing`/`ZSpacing` from `validation_metadata.csv` (the script's default spacing of 1 mm would be wrong)
- skips volumes already encoded (resumable)
- prints errors in the log immediately and stops after 10 consecutive failures
- logs failures to `encode_failures.csv`

- **No rescale:** the `valid_fixed` volumes are already in HU (minimum about -1000 to -1024), so slope and intercept are **not** applied (`--use-rescale` off).
- **Output:** `/workspace/data/ctchat_work/embeddings/<VolumeName>.npz`, key `arr`, shape `(1, 24, 24, 24, 512)` float32, about 27 MB each (about 85 GB total)
- **Speed:** about 7 s per volume on one 4090, about 6 hours in total

```bash
cd /workspace/data/ctchat_work
CUDA_VISIBLE_DEVICES=<free GPU> nohup $PY -u /workspace/src/scripts/encode_all.py \
  --metadata /workspace/data/hf/dataset/metadata/validation_metadata.csv \
  --volumes  /workspace/data/hf/dataset/valid_fixed \
  --work     /workspace/data/ctchat_work \
  --script   /workspace/src/CT-CHAT/llava/serve/encode_script.py \
  > encode_log.txt 2>&1 &
```

### Prompts

CT-CHAT was trained on questions in this format, taken from `dataset/vqa/*.json`:

```
<image>
<question><tag>
```

- `<image>` (first question of a conversation only) marks where the scan's visual tokens go. Without it, the model doesn't see the scan.
- The tag at the end decides the type and length of answer, and in the training data it comes **with no space** after the question:

| Tag | Answer type |
|---|---|
| `<report_generation>` | full report |
| `<long_answer>` | a sentence or two |
| `<short_answer>` | a few words (misspelled in the code, see above) |
| `<multiple_choice>` | choose an option |

`scripts/prompts.json`:

```json
{
  "report": "<image>\nCould you write the radiology report for this chest CT scan?<report_generation>",
  "nodule": "<image>\nAre there any nodules in the lungs?<long_answer>"
}
```

- **report:** the most common report-generation wording in `valid_vqa.json` (148 times)
- **nodule:** the most common nodule question (33 times). In the training data, nodule questions always use `<long_answer>`. It appears there as a follow-up question, but here every prompt is its own conversation, so `<image>` is added.

### Inference

`scripts/ctchat_batch.py` is based on CT-CHAT's `llava/serve/ctchat_validation_llama.py`, with the same model loading, `llama3` conversation template, image handling and `generate()` call. The differences:
- it asks the prompts in `prompts.json` rather than replaying the whole VQA validation file
- each prompt gets a **fresh conversation**, so the nodule answer can't see the report
- each answer is **saved immediately** to a `.jsonl` file, and finished (volume, prompt) pairs are skipped on rerun (the original saves only at the end)
- special tokens are stripped from the answers

**Settings:**
- temperature 0 (greedy, deterministic; the original's default)
- `max_new_tokens` 512
- fp16 (no 8-bit/4-bit)
- conversation mode `llama3`

```bash
cd /workspace/data/ctchat_results
CUDA_VISIBLE_DEVICES=<free GPU> nohup $PY -u /workspace/src/scripts/ctchat_batch.py \
  --model-path /workspace/data/models/CT-CHAT/llava-llama3.1-8b-lora \
  --model-base /workspace/data/models/llama-3.1-8b \
  --embeddings /workspace/data/ctchat_work/embeddings \
  --prompts    /workspace/src/scripts/prompts.json \
  --out        /workspace/data/ctchat_results/valid_fixed_llama8b.jsonl \
  > batch_log.txt 2>&1 &
```

Add `--limit 2` and a different `--out` for a test run.

**Output:** one JSON line per answer (3,035 volumes × 2 prompts = 6,070 lines), with the fields `volume`, `prompt_id`, `prompt`, `answer`, `temperature`, `max_new_tokens`, `precision`, `seconds`. Read it with `pd.read_json(path, lines=True)`.

The harmless warnings about `temperature`/`top_p` during generation come from Llama's default generation config. Greedy decoding ignores both settings.

### Running CT-CHAT on the full validation set

This runs `scripts/ctchat_batch.py` on every encoded validation volume with both prompts in `scripts/prompts.json`: **3,039 volumes × 2 prompts = 6,078 answers**. It assumes the setup above is done: environment, patch applied, weights downloaded, the `llava-llama3.1-8b-lora` symlink, and all volumes encoded.

#### Time it took

| | |
|---|---|
| Hardware | 1× RTX 4090 (GPU 1), fp16, nothing else running on that card |
| Report prompt | 7.0 s per volume on average (range 3.5–15.1 s), about 252 tokens per report |
| Nodule prompt | 0.7 s per volume on average (range 0.5–1.3 s), about 16 tokens per answer |
| **Total** | **about 7.7 s per volume, about 6.5 hours** for 3,039 volumes (plus about 1 minute to load the model) |
| Run | started 2026-12-07 evening, finished overnight |

Expect it to be slower if another user's job is using the same GPU.

#### 1. Choose a GPU

```bash
nvidia-smi --query-gpu=index,memory.used,memory.total --format=csv
```

The model needs about **17 GB free on one card** (less than about 7,000 MiB used). Free memory on two cards can't be combined. Check that none of your own servers are still holding a card (`ps aux | grep -E "llava.serve|ctchat_batch" | grep -v grep`; stop them with `pkill -f llava.serve`). If neither card has room, wait. `--load-8bit` (about 9 GB) also works, but then use it for the whole run and record it.

#### 2. Start the run

```bash
cd /workspace/data/ctchat_results
PY=/workspace/home/envs/ctchat/bin/python
CUDA_VISIBLE_DEVICES=<GPU> nohup $PY -u /workspace/src/scripts/ctchat_batch.py \
  --model-path /workspace/data/models/CT-CHAT/llava-llama3.1-8b-lora \
  --model-base /workspace/data/models/llama-3.1-8b \
  --embeddings /workspace/data/ctchat_work/embeddings \
  --prompts    /workspace/src/scripts/prompts.json \
  --out        /workspace/data/ctchat_results/valid_fixed_llama8b.jsonl \
  > batch_log.txt 2>&1 &
```

- `nohup ... &` keeps it running after you disconnect (tmux isn't installed).
- For a test, add `--limit 2` and use a different `--out` file.

#### 3. Check it started correctly

```bash
tail -f /workspace/data/ctchat_results/batch_log.txt     # Ctrl+C stops watching, not the job
```

**A correct start** shows `Loading LLaVA from base model...`, `Loading additional LLaVA weights...`, `Loading LoRA weights...` and `Merging LoRA weights...`, then progress lines such as `[1/6078] valid_1_a_1 report (7.1 s, ~6.5 h left): ...`.

**Stop it (`pkill -f ctchat_batch.py`) and fix the command if you see:**

| Log shows | Cause | Fix |
|---|---|---|
| `Merging weights` without "LLaVA"/"LoRA" lines, then `model_kwargs are not used by the model: ['images', 'image_sizes']` | `--model-path` uses the original folder name `llama_3.1_8b`, so it loaded as text-only Llama | use `.../llava-llama3.1-8b-lora` |
| `Some parameters are on the meta device because they were offloaded to the cpu` | not enough free memory on that GPU; part of the model went to RAM (extremely slow) | use the other card, or wait |
| `size mismatch for model.embed_tokens.weight` | the CT-CHAT patch isn't applied | `git -C CT-CHAT apply ../patches/ctchat_fixes.patch` |

Warnings about `temperature`/`top_p` are harmless.

#### 4. Monitoring (optional)

- **Progress:** `tail -3 /workspace/data/ctchat_results/batch_log.txt`
- **GPU log:** records temperature, power and load on both GPUs every 30 s, useful if AXIS03 shuts down again:
  ```bash
  nohup nvidia-smi --query-gpu=timestamp,index,temperature.gpu,power.draw,power.limit,utilization.gpu,memory.used,clocks_throttle_reasons.active \
    --format=csv -l 30 >> /workspace/data/gpu_monitor.csv 2>&1 &
  ```
- **Temperature watchdog:** pauses the job at 85 °C and resumes it at 75 °C:
  `nohup /workspace/src/scripts/gpu_watchdog.sh <GPU> 85 75 > /workspace/data/ctchat_results/watchdog_log.txt 2>&1 &`
  If you stop the watchdog while the job is paused, resume the job with `pkill -CONT -f ctchat_batch.py`.

#### 5. If it stops (shutdown, container restart, out of memory)

Run **exactly the same command** again. Each answer is saved as soon as it's generated, and on restart the script skips every (volume, prompt) pair already in the output file. The first log line says how many are already saved and how many are left.

#### 6. Check the output when it's done

The log ends with `Done.`. Then:

```bash
$PY - << 'EOF'
import pandas as pd
from transformers import AutoTokenizer
df = pd.read_json("/workspace/data/ctchat_results/valid_fixed_llama8b.jsonl", lines=True)
print(len(df), "answers |", df.volume.nunique(), "volumes")
print(df.prompt_id.value_counts().to_string())
print("duplicates:", df.duplicated(["volume", "prompt_id"]).sum(),
      "| empty answers:", (df.answer.str.strip() == "").sum())
tok = AutoTokenizer.from_pretrained("/workspace/data/models/CT-CHAT/llama_3.1_8b")
df["tokens"] = df.answer.map(lambda s: len(tok(s, add_special_tokens=False).input_ids))
print(df.groupby("prompt_id")[["tokens", "seconds"]].describe().round(1).T.to_string())
print("answers cut off at the 512-token limit:", (df.tokens >= 505).sum())
EOF
```

**Output:** `/workspace/data/ctchat_results/valid_fixed_llama8b.jsonl`, one JSON line per answer, with the fields `volume`, `prompt_id`, `prompt`, `answer`, `temperature`, `max_new_tokens`, `precision`, `seconds`.

#### Results of the 2026-12-07 run

- **Complete:** 6,078 answers (3,039 per prompt), no duplicates, no empty answers.
- **Cut-off reports:** 23/3,039 reports (0.8%) reached the 512-token limit because of repetitive generation (a phrase repeated until the limit, a known failure of greedy decoding). They're kept and scored as generated. A higher limit would only lengthen the loops. The list is in `cut_off_reports.txt`.
- **Nodule question:** CT-CHAT answered **"Yes"** for **all 3,039 volumes**, with only 16 distinct answers (2,402 identical: "Yes, there are millimetric nonspecific nodules in both lungs."). So the direct question doesn't discriminate between volumes. The answer is driven by the question, not the scan (see Diagnostics). A suspected cause, **not yet checked**: the VQA questions were generated from each report's content, so nodule questions were mostly asked about scans whose reports mention nodules.
- **Reports collapse toward one "normal" report:** only **411 distinct reports** for 3,039 volumes. Details below.

#### Diagnostics: is CT-CHAT using the scan?

The low variety of the reports raised the possibility of a broken pipeline (scan not reaching the model). The checks below rule that out. They show the model **does** use the scan, detects large findings, misses small ones (including lung nodules), and falls back to a generic normal report when it finds nothing clear.

**1. Report variety**

| | |
|---|---|
| Distinct reports | 411 of 3,039 |
| Most common report | used for **752 volumes (25%)**: a completely normal chest CT ("...no nodular or infiltrative lesion is detected...", no effusion, normal heart and mediastinum) |
| Top 10 reports | 1,827 volumes (60%) |
| Reports used for only one volume | 237 |
| Reports mentioning "nodul" | 76.4% |

For those 752 volumes, the normal report says "no nodular lesion" while the nodule question says "yes", which confirms the direct question ignores the scan.

**2. Pipeline checks**

- **Projector weights load:** after `builder.py`'s key renaming, every projector tensor in `non_lora_trainables.bin` (`model.mm_projector.attn_pool.*`, `.ln.*`, `.proj.*`) and `model.embed_tokens.weight` match the model, so they load (`load_state_dict(strict=False)` would silently skip mismatches). `lm_head.weight` isn't in the file, so it stays the base Llama weights.
- **Embeddings differ between volumes:** across 20 volumes, the cosine similarity of mean-pooled embeddings between different volumes is mean 0.82 (min 0.30, max 0.99). Values are sensible (mean about 0, std about 0.04, no NaN).

**3. Image sensitivity test**

One volume (A, which got a one-of-a-kind report in the full run) was run with its real embedding, all zeros and Gaussian noise (same std), alongside a second unique volume (B) and a volume that got the common normal report (N). Report prompt only, same settings as the full run. Setup and outputs: `/workspace/data/ctchat_results/sensitivity/`.

| Input | Output |
|---|---|
| A, real | specific abnormal report (emphysema, bilateral lower-lobe atelectasis, millimetric nodules, non-contrast, atheromatous plaques) |
| B, real | similar style, different findings (linear atelectasis, nonspecific nodules) |
| A, zeros | breaks down completely ("TheTheThe...") |
| A, noise | **exactly the common normal report** |
| N, real | **exactly the common normal report** |

So the scan **does** change the output, and the pipeline works. The normal report is the model's **fallback when the image features carry no recognizable abnormality**.

**4. Are the normal-report volumes actually normal?**

The volumes were split by whether CT-CHAT wrote the common normal report, then each group's true labels were compared (`dataset/multi_abnormality_labels/` validation labels):

| | Normal report (752) | Other reports (2,287) |
|---|---|---|
| Truly normal (0 of 18 findings) | **13.8%** | 10.6% |
| Mean number of true findings | **2.78** | 3.69 |

The normal report is **wrong for about 6 in 7** of the volumes that received it (for comparison, only about 11% of all validation volumes are truly normal). But the group isn't random:

| Finding | Normal report | Other reports | |
|---|---|---|---|
| Pleural effusion | 2.7% | 15.6% | detected |
| Cardiomegaly | 3.2% | 13.2% | detected |
| Interlobular septal thickening | 3.6% | 9.7% | detected |
| Medical material | 5.1% | 12.0% | detected |
| Consolidation | 13.2% | 21.1% | detected |
| Lung opacity | 30.1% | 41.9% | detected |
| **Lung nodule** | **52.1%** | **42.4%** | **missed** |
| Peribronchial thickening | 13.4% | 11.1% | missed |
| Bronchiectasis | 12.0% | 10.5% | missed |
| Hiatal hernia | 12.9% | 14.0% | missed |
| Pulmonary fibrotic sequela | 24.7% | 28.2% | missed |
| Emphysema | 15.7% | 21.1% | weakly detected |

- **Large, high-contrast findings** (effusion, enlarged heart, consolidation, devices) are much rarer in the normal-report group: when they're present, CT-CHAT usually writes an abnormal report.
- **Small or subtle findings**, above all **lung nodules**, are as common or more common in the normal-report group: CT-CHAT often misses them and writes "no nodular lesion".

**Interpretation:** this fits the resolution of CT-CHAT's input. The encoder turns each scan into a 24×24×24 grid where each patch covers about 15×15×15 mm after resampling, and the projector compresses it further. A few-millimetre nodule is a small part of one patch, while an effusion or cardiomegaly spans many. When nothing abnormal is clearly encoded, the model defaults to the most common report in its training data.

**Consequence for this project:** for lung nodules, the direct question is uninformative (always "yes"), and the generated reports often miss nodules. The CT-CLIP vs CT-CHAT comparison will show this. Both use the same encoder, but CT-CLIP decides from the features directly, while CT-CHAT has to express the finding in generated text.

<details>
<summary>Commands for the diagnostics</summary>

```bash
PY=/workspace/home/envs/ctchat/bin/python
RES=/workspace/data/ctchat_results/valid_fixed_llama8b.jsonl

# 1. report variety
$PY -c "
import pandas as pd
df = pd.read_json('$RES', lines=True); rep = df[df.prompt_id=='report'].answer; vc = rep.value_counts()
print(rep.nunique(), 'distinct |', vc.iloc[0], 'most common |', vc.head(10).sum(), 'top10 |', (vc==1).sum(), 'single |',
      rep.str.contains('nodul', case=False).mean().round(3), 'mention nodule')"

# 2a. projector keys
$PY -c "
import torch
sd = torch.load('/workspace/data/models/CT-CHAT/llama_3.1_8b/non_lora_trainables.bin', map_location='cpu')
m = {(k[11:] if k.startswith('base_model.') else k) for k in sd}
m = {(k[6:] if k.startswith('model.') else k) for k in m} if any(k.startswith('model.model.') for k in m) else m
print(sorted(k for k in m if 'mm_projector' in k or 'embed_tokens' in k or 'lm_head' in k))"

# 2b. embedding similarity (20 volumes)
$PY -c "
import numpy as np, glob
f = sorted(glob.glob('/workspace/data/ctchat_work/embeddings/*.npz'))[::150][:20]
X = np.stack([np.load(x)['arr'].reshape(-1,512).mean(0) for x in f]); X /= np.linalg.norm(X, axis=1, keepdims=True)
s = (X @ X.T)[~np.eye(len(f), dtype=bool)]; print(s.mean().round(4), s.min().round(4), s.max().round(4))"

# 3. sensitivity test: see /workspace/data/ctchat_results/sensitivity/ (emb/*.npz, report_only.json, sensitivity.jsonl),
#    run with ctchat_batch.py --embeddings emb --prompts report_only.json --out sensitivity.jsonl

# 4. normal report vs true labels
$PY - << 'EOF'
import pandas as pd
df = pd.read_json("/workspace/data/ctchat_results/valid_fixed_llama8b.jsonl", lines=True)
rep = df[df.prompt_id == "report"].set_index("volume").answer
lab = pd.read_csv("<validation labels csv>")
lab["volume"] = lab["VolumeName"].str.replace(".nii.gz", "", regex=False); lab = lab.set_index("volume")
F = [c for c in lab.columns if c != "VolumeName"]
lab["n_abnormal"] = lab[F].sum(axis=1)
lab["got_normal_report"] = rep.reindex(lab.index) == rep.value_counts().index[0]
print(lab.groupby("got_normal_report")["n_abnormal"].describe())
print(lab.groupby("got_normal_report")[F].mean().T.round(3))
EOF
```
</details>

#### Open questions

- [ ] **Training-data bias for the nodule question:** check the share of "yes" answers to nodule questions in `valid_vqa.json`/`train_vqa.json`.
- [ ] **`valid_fixed` vs original `valid`:** CT-CHAT was trained on embeddings of the original CT-RATE volumes. If `valid_fixed` volumes are oriented differently, inputs differ from training, which could worsen detection of small findings. Test: encode about 20 original `valid` volumes, run CT-CHAT, and compare report variety and accuracy with their `valid_fixed` versions.
- [ ] **Full scoring:** apply the CT-RATE text classifier to the generated reports (and nodule answers), compute per-finding precision/recall/F1 against the validation labels, and compare lung nodules with CT-CLIP.

### Chat page (interactive)

Optional, for trying individual scans. It uses the same GPU memory as batch inference, so don't run both on the same card. Run from `/workspace/src/CT-CHAT` in one terminal (the `ulimit` applies only to processes started from that terminal):

```bash
ulimit -n $(ulimit -Hn)       # avoids "Too many open files"
PY=/workspace/home/envs/ctchat/bin/python
nohup $PY -m llava.serve.controller --host 0.0.0.0 --port 10000 > /workspace/data/controller.log 2>&1 &
nohup $PY -m llava.serve.gradio_web_server --controller http://localhost:10000 --model-list-mode reload > /workspace/data/gradio.log 2>&1 &
CUDA_VISIBLE_DEVICES=<free GPU> nohup $PY -m llava.serve.model_worker --host 0.0.0.0 \
  --controller http://localhost:10000 --port 40000 --worker http://localhost:40000 \
  --model-path /workspace/data/models/CT-CHAT/llava-llama3.1-8b-lora \
  --model-base /workspace/data/models/llama-3.1-8b \
  > /workspace/data/worker.log 2>&1 &
```

- **View from AXIS08:** `ssh -L 7860:localhost:7860 aoibhe@<AXIS03 IP address>` (the hostname `axis03` no longer resolves since the machine was moved; get the IP from `echo $SSH_CONNECTION` on AXIS03, the third field), then open `http://localhost:7860`.
- **Uploads:** the page takes `.nii.gz` uploads. `valid_fixed` scans are already in HU, so use **slope 1, intercept 0** (the page's example uses intercept -1024, which is for raw values).
- **Answer type:** the dropdown adds the answer-type tag (with a space before it).
- **Stop everything:** `pkill -f llava.serve`

**Known issues:**
- Gradio 6 is installed, but CT-CHAT's page was written for Gradio 4. Styling is ignored (with a warning about `theme/css/js`).
- "Too many open files": check `ulimit -n`. If the open-file count of `gradio_web_server` keeps climbing (`ls /proc/<pid>/fd | wc -l`), install `gradio==4.16.0` with the constraints file.

### Troubleshooting notes

- **`torch.cuda.is_available()` is False / "Can't initialize NVML":** the container lost access to the GPUs. Restarting the container fixed it.
- **CUDA out of memory partway through a run:** another user's job took memory on the same GPU (seen during encoding: a 16 GB job appeared on GPU 1). Move to the other card, or wait.
- **AXIS03 shutdowns:** all long jobs are run with `nohup` (tmux isn't installed) and are resumable; rerun the same command. After a shutdown, check the newest `.npz` files load properly before resuming encoding (a file being written at the time can be damaged).
- **`hf download <repo> <file>` not accepted:** use `huggingface_hub.hf_hub_download` from Python instead (as above).

