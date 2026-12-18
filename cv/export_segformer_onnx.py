"""Export a Hugging Face SegFormer (e.g. rbh227/rescuenet-segformer) to an ONNX file.

It matches the preprocessing of SAS's ESP ONNX example, so a future ESP project could reuse it.

The exported graph matches what the SAS ESP model reader already produces for the
YOLO example (letterbox -> BGR2RGB -> zero_one -> NCHW), so ESP preprocessing is unchanged:

  input  'images'     float32 [1, 3, S, S]  RGB scaled 0-1
  output 'class_map'  int64   [1, S, S]     argmax class per pixel
  output 'confidence' float32 [1, S, S]     max softmax probability per pixel

ImageNet mean/std normalization, logit upsampling (SegFormer predicts at 1/4 resolution),
softmax and argmax are all folded into the graph, so a postprocess only has to
find blobs in 'class_map'.

Usage:
  python export_segformer_onnx.py rbh227/rescuenet-segformer models/rescuenet-segformer --size 1024
"""

import argparse
import json
import os
import time

import numpy as np
import torch
import torch.nn.functional as F
from huggingface_hub import snapshot_download
from transformers import SegformerForSemanticSegmentation

IMAGENET_MEAN = [0.485, 0.456, 0.406]
IMAGENET_STD = [0.229, 0.224, 0.225]


class EspSegformer(torch.nn.Module):
    def __init__(self, model, class_logit_offsets=None):
        super().__init__()
        self.model = model
        self.register_buffer("mean", torch.tensor(IMAGENET_MEAN).view(1, 3, 1, 1))
        self.register_buffer("std", torch.tensor(IMAGENET_STD).view(1, 3, 1, 1))
        n = model.config.num_labels
        off = torch.zeros(n) if class_logit_offsets is None else torch.tensor(class_logit_offsets, dtype=torch.float32)
        # per-class logit offsets: the calibrated decision threshold (e.g. Road-Blocked -ln 2) baked into the graph
        self.register_buffer("offsets", off.view(1, n, 1, 1))

    def forward(self, images):
        x = (images - self.mean) / self.std
        logits = self.model(pixel_values=x).logits + self.offsets
        logits = F.interpolate(logits, size=images.shape[-2:], mode="bilinear", align_corners=False)
        probs = torch.softmax(logits, dim=1)
        confidence, class_map = probs.max(dim=1)
        return class_map, confidence


def download(repo, attempts=8):
    for i in range(attempts):
        try:
            return snapshot_download(repo)
        except Exception as e:  # HF intermittently returns 5xx
            wait = 5 * (i + 1)
            print(f"download attempt {i + 1} failed ({type(e).__name__}); retrying in {wait}s")
            time.sleep(wait)
    raise SystemExit(f"Could not download {repo}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("repo")
    ap.add_argument("out_dir")
    ap.add_argument("--size", type=int, default=1024, help="Fixed square input size (static shape for ESP)")
    ap.add_argument("--opset", type=int, default=17)
    ap.add_argument("--threshold", action="append", default=[], metavar="CLASS=K",
                    help="Bake a decision threshold into the graph: CLASS is k times harder to win "
                         "(logit offset -ln k), e.g. --threshold Road-Blocked=2")
    ap.add_argument("--fp16", action="store_true", help="Also write a half-precision copy (float32 inputs/outputs kept)")
    args = ap.parse_args()

    local = args.repo if os.path.isdir(args.repo) else download(args.repo)
    model = SegformerForSemanticSegmentation.from_pretrained(local).eval()
    id2label = {int(k): v for k, v in model.config.id2label.items()}
    print("classes:", id2label)
    label2id = {v: k for k, v in id2label.items()}
    offsets = [0.0] * len(id2label); thresholds = {}
    for t in args.threshold:
        name, k = t.split("="); offsets[label2id[name]] = -float(np.log(float(k))); thresholds[name] = float(k)

    os.makedirs(args.out_dir, exist_ok=True)
    wrapped = EspSegformer(model, offsets).eval()
    dummy = torch.rand(1, 3, args.size, args.size)
    onnx_path = os.path.join(args.out_dir, f"segformer_{args.size}x{args.size}.onnx")
    torch.onnx.export(wrapped, (dummy,), onnx_path, input_names=["images"],
                      output_names=["class_map", "confidence"], opset_version=args.opset,
                      dynamo=False)
    with open(os.path.join(args.out_dir, "labels.txt"), "w") as f:
        f.write("\n".join(id2label[i] for i in range(len(id2label))) + "\n")
    with open(os.path.join(args.out_dir, "export_info.json"), "w") as f:
        json.dump({"source_repo": args.repo, "input_size": args.size, "opset": args.opset,
                   "inputs": {"images": "float32 [1,3,S,S] RGB 0-1"},
                   "outputs": {"class_map": "int64 [1,S,S]", "confidence": "float32 [1,S,S]"},
                   "decision_thresholds_k": thresholds, "class_logit_offsets": offsets,
                   "id2label": id2label}, f, indent=2)

    # parity check: ONNX vs PyTorch on a random image
    import onnxruntime as ort
    sess = ort.InferenceSession(onnx_path, providers=["CPUExecutionProvider"])
    with torch.no_grad():
        ref_cls, ref_conf = wrapped(dummy)
    onnx_cls, onnx_conf = sess.run(None, {"images": dummy.numpy()})
    agree = (onnx_cls == ref_cls.numpy()).mean()
    print(f"exported {onnx_path} ({os.path.getsize(onnx_path) / 1e6:.0f} MB)")
    print(f"parity: class agreement {agree:.4%}, max confidence diff "
          f"{np.abs(onnx_conf - ref_conf.numpy()).max():.2e}")

    if args.fp16:
        import onnx
        from onnxconverter_common import float16
        m16 = float16.convert_float_to_float16(onnx.load(onnx_path), keep_io_types=True)
        p16 = onnx_path.replace(".onnx", "_fp16.onnx")
        onnx.save(m16, p16)
        s16 = ort.InferenceSession(p16, providers=["CPUExecutionProvider"])
        c16, _ = s16.run(None, {"images": dummy.numpy()})
        print(f"exported {p16} ({os.path.getsize(p16) / 1e6:.0f} MB); fp16 vs fp32 class agreement "
              f"{(c16 == onnx_cls).mean():.4%} (random input)")


if __name__ == "__main__":
    main()
