#!/usr/bin/env python
"""Batch CT-CHAT inference on precomputed CT-CLIP embeddings (.npz).

Based on CT-CHAT's llava/serve/ctchat_validation_llama.py, using the same
model loading, "llama3" conversation template, image handling and generate()
call. The differences:
  * you choose the questions (a small JSON file of prompts) instead of
    replaying the whole VQA validation JSON
  * each prompt is asked in its own fresh conversation (the original keeps one
    conversation per scan, so later answers can see earlier ones)
  * results are written one line at a time to a .jsonl file, and finished
    (volume, prompt) pairs are skipped on restart, so a shutdown loses at most
    one answer (the original saves only at the very end)
  * special tokens are stripped from the answers

prompts.json example:
    {"report": "<report-request wording>", "nodule": "<nodule question>"}

Example (test on 2 scans):
    CUDA_VISIBLE_DEVICES=0 python ctchat_batch.py \
        --model-path /workspace/data/models/CT-CHAT/llama_3.1_8b \
        --model-base /workspace/data/models/llama-3.1-8b \
        --embeddings /workspace/data/ctchat_work/embeddings \
        --prompts    /workspace/src/scripts/prompts.json \
        --out        /workspace/data/ctchat_results/test.jsonl \
        --limit 2
"""
import argparse
import json
import sys
import time
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("--ctchat-dir", default="/workspace/src/CT-CHAT", help="CT-CHAT repo (for the llava package)")
parser.add_argument("--model-path", required=True, help="CT-CHAT adapter folder, e.g. .../CT-CHAT/llama_3.1_8b")
parser.add_argument("--model-base", required=True, help="base Llama 3.1 8B Instruct folder")
parser.add_argument("--embeddings", required=True, help="folder of <volume>.npz files from encode_all.py")
parser.add_argument("--prompts", required=True, help='JSON file: {"prompt_id": "question text", ...}')
parser.add_argument("--out", required=True, help="results .jsonl (appended to; reruns resume)")
parser.add_argument("--volumes", default=None,
                    help="optional text file of volume names to run, one per line (default: every .npz)")
parser.add_argument("--limit", type=int, default=None, help="only the first N volumes (for testing)")
parser.add_argument("--temperature", type=float, default=0.0, help="0 = greedy/deterministic (the original's default)")
parser.add_argument("--max-new-tokens", type=int, default=512, help="the original's default is 512")
parser.add_argument("--conv-mode", default="llama3", help="the original forces llama3")
parser.add_argument("--load-8bit", action="store_true")
parser.add_argument("--load-4bit", action="store_true")
args = parser.parse_args()

sys.path.insert(0, args.ctchat_dir)
import numpy as np  # noqa: E402
import torch  # noqa: E402
from llava.constants import (IMAGE_TOKEN_INDEX, DEFAULT_IMAGE_TOKEN,  # noqa: E402
                             DEFAULT_IM_START_TOKEN, DEFAULT_IM_END_TOKEN)
from llava.conversation import conv_templates  # noqa: E402
from llava.model.builder import load_pretrained_model  # noqa: E402
from llava.utils import disable_torch_init  # noqa: E402
from llava.mm_utils import tokenizer_image_token, get_model_name_from_path  # noqa: E402

# ---- prompts ----
with open(args.prompts) as fh:
    prompts = json.load(fh)
if not isinstance(prompts, dict) or not prompts:
    sys.exit('--prompts must be a JSON object like {"report": "...", "nodule": "..."}')

# ---- which volumes ----
emb_dir = Path(args.embeddings)
if args.volumes:
    with open(args.volumes) as fh:
        names = [line.strip().replace(".nii.gz", "").replace(".npz", "") for line in fh if line.strip()]
else:
    names = sorted(f.stem for f in emb_dir.glob("*.npz"))
if args.limit:
    names = names[:args.limit]

# ---- resume: skip (volume, prompt_id) pairs already in the output ----
out_path = Path(args.out)
out_path.parent.mkdir(parents=True, exist_ok=True)
done = set()
if out_path.exists():
    with open(out_path) as fh:
        for line in fh:
            try:
                rec = json.loads(line)
                done.add((rec["volume"], rec["prompt_id"]))
            except (json.JSONDecodeError, KeyError):
                pass  # e.g. a half-written last line after a shutdown
todo = [(n, pid) for n in names for pid in prompts if (n, pid) not in done]
print(f"{len(names)} volumes x {len(prompts)} prompts | {len(done)} answers already saved | "
      f"{len(todo)} to run now", flush=True)
if not todo:
    sys.exit(0)

# ---- model (same call as the original script) ----
disable_torch_init()
model_name = get_model_name_from_path(args.model_path)
tokenizer, model, _, _ = load_pretrained_model(args.model_path, args.model_base, model_name,
                                               args.load_8bit, args.load_4bit, device="cuda")
use_im_start_end = getattr(model.config, "mm_use_im_start_end", False)


def with_image_token(question):
    """Put the image placeholder before the question, as LLaVA does, unless it's already there."""
    if DEFAULT_IMAGE_TOKEN in question:
        return question
    if use_im_start_end:
        return DEFAULT_IM_START_TOKEN + DEFAULT_IMAGE_TOKEN + DEFAULT_IM_END_TOKEN + "\n" + question
    return DEFAULT_IMAGE_TOKEN + "\n" + question


current, image_tensor, image_size = None, None, None
start = time.time()
with open(out_path, "a") as out_fh:
    for i, (name, pid) in enumerate(todo, 1):
        npz = emb_dir / f"{name}.npz"
        if not npz.exists():
            print(f"[{i}/{len(todo)}] {name} {pid}: MISSING {npz}", flush=True)
            continue
        if name != current:
            arr = np.load(npz)["arr"]
            image_size = arr.size  # same as the original script
            image_tensor = torch.tensor(arr).to(model.device, dtype=torch.float16)
            current = name

        conv = conv_templates[args.conv_mode].copy()
        conv.append_message(conv.roles[0], with_image_token(prompts[pid]))
        conv.append_message(conv.roles[1], None)
        prompt = conv.get_prompt()
        input_ids = tokenizer_image_token(prompt, tokenizer, IMAGE_TOKEN_INDEX,
                                          return_tensors="pt").unsqueeze(0).to(model.device)

        t0 = time.time()
        with torch.inference_mode():
            output_ids = model.generate(
                input_ids,
                images=image_tensor,
                image_sizes=[image_size],
                do_sample=args.temperature > 0,
                temperature=args.temperature,
                max_new_tokens=args.max_new_tokens,
                use_cache=True)
        answer = tokenizer.decode(output_ids[0], skip_special_tokens=True).strip()

        record = {"volume": name, "prompt_id": pid, "prompt": prompts[pid], "answer": answer,
                  "temperature": args.temperature, "max_new_tokens": args.max_new_tokens,
                  "precision": "4bit" if args.load_4bit else "8bit" if args.load_8bit else "fp16",
                  "seconds": round(time.time() - t0, 1)}
        out_fh.write(json.dumps(record) + "\n")
        out_fh.flush()

        per_item = (time.time() - start) / i
        hours_left = per_item * (len(todo) - i) / 3600
        preview = answer.replace("\n", " ")[:80]
        print(f"[{i}/{len(todo)}] {name} {pid} ({record['seconds']} s, ~{hours_left:.1f} h left): {preview}",
              flush=True)

print("Done.", flush=True)