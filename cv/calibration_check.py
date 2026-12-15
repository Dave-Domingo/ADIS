"""Calibration check: is over-flagging of Road-Blocked a decision bias (fixable with a threshold) or a
feature problem (needs different training)?

Scores each validation image once with a training checkpoint, keeps the stitched per-pixel logits,
then re-decides the class map with increasing penalties on the Road-Blocked logit
(offset = -ln(k) makes "blocked" k times harder to win). Same tiling, stitching and metric
definitions as evaluate_seg.py / training validation.

Theory: training saw Road-Blocked ~8x more often than reality (crop sampling) and weighted it 3x
(loss), so a pure prior shift would be undone around k ~ 24 (offset ~ -3.2).

Usage: python calibration_check.py <hf_checkpoint_dir> [--val data/rescuenet_val] [--selection selection_valfast.csv]
"""

import argparse
import csv
import json
import math
import os
import sys

import numpy as np
import torch
import torch.nn.functional as F

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from evaluate_seg import BLOB_HIT, blobs  # noqa: E402
from train_segformer import CLASSES, MEAN, RB, RC, STD, VEH, read_mask, read_rgb, starts  # noqa: E402

FACTORS = [1, 2, 3, 5, 10, 24, 50]
FLAG_PCT = 0.5


@torch.no_grad()
def stitched_logits(model, rgb, tile=1024, overlap=256):
    h, w = rgb.shape[:2]
    x = (rgb.astype(np.float32) / 255.0 - MEAN) / STD
    out = torch.zeros((len(CLASSES), h, w), dtype=torch.float16, device="cuda"); m = overlap // 2
    for y in starts(h, tile, tile - overlap):
        for xx in starts(w, tile, tile - overlap):
            ch, cw = min(tile, h - y), min(tile, w - xx)
            crop = np.zeros((tile, tile, 3), np.float32); crop[:ch, :cw] = x[y:y + ch, xx:xx + cw]
            t = torch.from_numpy(crop.transpose(2, 0, 1))[None].cuda()
            with torch.autocast("cuda", dtype=torch.bfloat16):
                lg = model(pixel_values=t).logits
            lg = F.interpolate(lg.float(), size=(tile, tile), mode="bilinear", align_corners=False)[0, :, :ch, :cw]
            l = m if xx > 0 else 0; r = cw - (m if xx + cw < w else 0)
            tp = m if y > 0 else 0; b = ch - (m if y + ch < h else 0)
            out[:, y + tp:y + b, xx + l:xx + r] = lg[:, tp:b, l:r].half()
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("checkpoint")
    ap.add_argument("--val", default="data/rescuenet_val")
    ap.add_argument("--selection", default="selection_valfast.csv")
    ap.add_argument("--out", help="Default: <checkpoint>/calibration.json")
    ap.add_argument("--per-image-factor", type=float, help="Also write per-image Road-Blocked tp/fp/fn at this k "
                    "(same columns as evaluate_seg.py per_image.csv) for paired comparisons")
    args = ap.parse_args()
    per_image = []

    from transformers import SegformerForSemanticSegmentation
    if args.checkpoint.endswith(".pt"):  # training resume state (e.g. last.pt): config from any best/ folder of the run
        run_dir = os.path.dirname(args.checkpoint)
        cfg_dir = os.path.join(run_dir, "best", sorted(os.listdir(os.path.join(run_dir, "best")))[0])
        model = SegformerForSemanticSegmentation.from_pretrained(cfg_dir)
        ck = torch.load(args.checkpoint, map_location="cpu", weights_only=False)
        model.load_state_dict(ck["model"])
        print(f"loaded {args.checkpoint}: epoch {ck['st']['epoch']} sample {ck['st']['sample']} step {ck['st']['step']}")
        if args.out is None:
            args.out = os.path.join(run_dir, f"calibration_epoch{ck['st']['epoch'] - 1:02d}.json")
        model = model.cuda().eval()
    else:
        model = SegformerForSemanticSegmentation.from_pretrained(args.checkpoint).cuda().eval()
    K = len(CLASSES)
    acc = {f: {"cm": torch.zeros(K * K, dtype=torch.int64, device="cuda"), "pos": [], "neg": [],
               "found": 0, "lab_blobs": 0, "real": 0, "pred_blobs": 0} for f in FACTORS}
    rows = list(csv.DictReader(open(os.path.join(args.val, args.selection))))
    for n, r in enumerate(rows, 1):
        rgb = read_rgb(os.path.join(args.val, "images", f"{r['image']}.jpg"))
        lab_np = read_mask(os.path.join(args.val, "labels", f"{r['image']}_lab.png"))
        lab = torch.from_numpy(lab_np.astype(np.int64)).cuda()
        logits = stitched_logits(model, rgb)
        lab_b = blobs(lab_np == RB)
        if args.per_image_factor:
            lg = logits.clone(); lg[RB] -= math.log(args.per_image_factor)
            p, l = (lg.argmax(0) == RB), (lab == RB)
            per_image.append({"image": r["image"], "group": r["group"], "rb_tp": int((p & l).sum()),
                              "rb_fp": int((p & ~l).sum()), "rb_fn": int((~p & l).sum())})
        for f in FACTORS:
            lg = logits.clone(); lg[RB] -= math.log(f)
            pred = lg.argmax(0)
            a = acc[f]
            a["cm"] += torch.bincount((lab.ravel() * K + pred.ravel()), minlength=K * K)
            pred_np = pred.to(torch.uint8).cpu().numpy()
            flagged = 100 * float((pred_np == RB).mean()) > FLAG_PCT
            a["pos" if (lab_np == RB).any() else "neg"].append(flagged)
            pred_b = blobs(pred_np == RB)
            a["found"] += sum((pred_np[b] == RB).mean() >= BLOB_HIT for b in lab_b); a["lab_blobs"] += len(lab_b)
            a["real"] += sum((lab_np[b] == RB).mean() >= BLOB_HIT for b in pred_b); a["pred_blobs"] += len(pred_b)
        if n % 25 == 0:
            print(f"  {n}/{len(rows)} images", flush=True)

    results = []
    for f in FACTORS:
        a = acc[f]; cm = a["cm"].cpu().numpy().reshape(K, K)
        iou = lambda k: cm[k, k] / max(cm[k].sum() + cm[:, k].sum() - cm[k, k], 1)
        results.append({"factor": f, "rb_logit_offset": round(-math.log(f), 3), "rb_iou": iou(RB),
                        "rb_precision": cm[RB, RB] / max(cm[:, RB].sum(), 1), "rb_recall": cm[RB, RB] / max(cm[RB].sum(), 1),
                        "rc_iou": iou(RC), "veh_iou": iou(VEH),
                        "blockages_found": int(a["found"]), "blockages_labelled": int(a["lab_blobs"]),
                        "pred_blobs_real": int(a["real"]), "pred_blobs": int(a["pred_blobs"]),
                        "negative_images_flagged": sum(a["neg"]), "negative_images": len(a["neg"])})
    out = args.out or os.path.join(args.checkpoint, "calibration.json")
    json.dump({"checkpoint": args.checkpoint, "selection": args.selection, "results": results},
              open(out, "w"), indent=2, default=float)
    if per_image:
        pi = out.replace(".json", f"_per_image_k{args.per_image_factor:g}.csv")
        with open(pi, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(per_image[0].keys())); w.writeheader(); w.writerows(per_image)
        print(f"per-image counts at k={args.per_image_factor:g} -> {pi}")
    print(f"\n{'k (harder)':>10} {'RB IoU':>7} {'Prec':>6} {'Recall':>7} {'RC IoU':>7} {'Veh':>6} {'found':>7} {'real blobs':>11} {'neg flagged':>12}")
    for x in results:
        print(f"{x['factor']:>10} {x['rb_iou']:7.3f} {x['rb_precision']:6.3f} {x['rb_recall']:7.3f} {x['rc_iou']:7.3f} "
              f"{x['veh_iou']:6.3f} {x['blockages_found']:>3}/{x['blockages_labelled']:<3} {x['pred_blobs_real']:>5}/{x['pred_blobs']:<5} "
              f"{x['negative_images_flagged']:>5}/{x['negative_images']}")
    print("baseline (val-fast 163):  RB IoU 0.496  Prec 0.700  Recall 0.630  RC 0.732  Veh 0.668  found 60/83  real 80/132  neg 13/100")


if __name__ == "__main__":
    main()
