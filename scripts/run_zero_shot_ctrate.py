from transformer_maskgit import CTViT
from transformers import BertTokenizer, BertModel
from ct_clip import CTCLIP
from zero_shot import CTClipInference
import torch

#run with command: python run_zero_shot_ctrate.py

tokenizer = BertTokenizer.from_pretrained('microsoft/BiomedVLP-CXR-BERT-specialized', do_lower_case=True)
text_encoder = BertModel.from_pretrained("microsoft/BiomedVLP-CXR-BERT-specialized")

text_encoder.resize_token_embeddings(len(tokenizer))

image_encoder = CTViT(
    dim = 512,
    codebook_size = 8192,
    image_size = 480,
    patch_size = 20,
    temporal_patch_size = 10,
    spatial_depth = 4,
    temporal_depth = 4,
    dim_head = 32,
    heads = 8
)

clip = CTCLIP(
    image_encoder = image_encoder,
    text_encoder = text_encoder,
    dim_image = 294912,
    dim_text = 768,
    dim_latent = 512,
    extra_latent_projection = False,         # whether to use separate projections for text-to-image vs image-to-text comparisons (CLOOB)
    use_mlm=False,
    downsample_image_embeds = False,
    use_all_token_embeds = False

)

import torch

ckpt = "/workspace/data/models/CT-CLIP-Related/CT-CLIP_v2.pt"
sd = torch.load(ckpt, map_location="cpu")
missing, unexpected = clip.load_state_dict(sd, strict=False)
print("MISSING   :", missing)
print("UNEXPECTED:", unexpected)

from ctclip_preprocess import install
install("hu")


inference = CTClipInference(
    clip,
    data_folder    = '/workspace/data/hf/dataset/valid_fixed',
    reports_file   = '/workspace/data/hf/dataset/radiology_text_reports/validation_reports.csv',
    meta_file      = '/workspace/data/hf/dataset/metadata/validation_metadata.csv',
    labels         = '/workspace/data/hf/dataset/multi_abnormality_labels/valid_predicted_labels.csv',
    results_folder = '/workspace/data/results/inference_zeroshot_fullgroundtruth_corrected/',
)
inference.print = print
inference.infer()
