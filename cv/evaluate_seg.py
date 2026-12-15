"""Evaluate a segmentation ONNX against labelled images (e.g. the RescueNet test set).

Uses the same inference path as the pipeline (score_tiles_seg.py): fixed-size tiles with
overlap, ESP-equivalent preprocessing (BGR -> RGB, 0-1, NCHW), tile cores stitched.

Reports:
  - pixel metrics per class (IoU, precision, recall), overall and per selection group
  - key confusions: Road-Blocked predicted as Road-Clear (missed blockage) and vice versa
  - blob level for Road-Blocked: share of labelled blockage blobs found, share of
    predicted blobs that are real
  - image level: does the model flag any blockage on images with / without one
Writes eval/metrics.json, eval/per_image.csv and side-by-side images eval/<id>_compare.jpg.

Usage:
  python evaluate_seg.py <data_dir> <model.onnx> <labels.txt> [--tile 1024 --overlap 256]
  <data_dir> must contain images/<id>.jpg, labels/<id>_lab.png and selection.csv (image, group)
"""

import argparse
import csv
import json
import os
import time

import cv2
import numpy as np
from ort_util import make_session

PALETTE_RGB = [(0, 0, 0), (0, 0, 255), (20, 255, 20), (255, 215, 0), (255, 0, 0), (139, 0, 0),
               (128, 0, 128), (128, 128, 128), (255, 0, 255), (0, 100, 0), (0, 128, 255)]
MIN_BLOB_PX = 2000      # ignore label/prediction specks smaller than this
BLOB_HIT = 0.25         # a blob counts as matched if >= 25% of its pixels overlap the other side
NEGATIVE_GROUPS = ("control", "hard_negative")  # images with no labelled blockage


def file_sha256(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def starts(size, tile, stride):
    if size <= tile:
        return [0]
    s = list(range(0, size - tile, stride))
    s.append(size - tile)
    return s


def predict(sess, bgr, tile, overlap):
    h, w = bgr.shape[:2]
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    out = np.zeros((h, w), np.uint8)
    m = overlap // 2
    for y in starts(h, tile, tile - overlap):
        for x in starts(w, tile, tile - overlap):
            crop = np.zeros((tile, tile, 3), np.float32)
            ch, cw = min(tile, h - y), min(tile, w - x)
            crop[:ch, :cw] = rgb[y:y + ch, x:x + cw]
            cls = sess.run(None, {"images": np.transpose(crop, (2, 0, 1))[None]})[0][0, :ch, :cw]
            l = m if x > 0 else 0; r = cw - (m if x + cw < w else 0)
            t = m if y > 0 else 0; b = ch - (m if y + ch < h else 0)
            out[y + t:y + b, x + l:x + r] = cls[t:b, l:r]
    return out


def blobs(mask):
    n, comp, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    return [comp == i for i in range(1, n) if stats[i, cv2.CC_STAT_AREA] >= MIN_BLOB_PX]


def class_metrics(cm, k):
    tp = cm[k, k]; fp = cm[:, k].sum() - tp; fn = cm[k, :].sum() - tp
    return {"iou": tp / max(tp + fp + fn, 1), "precision": tp / max(tp + fp, 1),
            "recall": tp / max(tp + fn, 1), "label_px": int(cm[k, :].sum()), "pred_px": int(cm[:, k].sum())}


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("data_dir")
    ap.add_argument("model")
    ap.add_argument("labels")
    ap.add_argument("--tile", type=int, default=1024)
    ap.add_argument("--overlap", type=int, default=256)
    ap.add_argument("--device", default="auto", choices=["auto", "cuda", "cpu"])
    ap.add_argument("--out-dir", help="Results folder (default <data_dir>/eval). Use one folder per model so runs never overwrite each other")
    ap.add_argument("--selection", default="selection.csv", help="Selection file inside data_dir (image, group)")
    args = ap.parse_args()

    names = [l.strip() for l in open(args.labels) if l.strip()]
    K = len(names)
    RB, RC, VEH = names.index("Road-Blocked"), names.index("Road-Clear"), names.index("Vehicle")
    sess = make_session(args.model, args.device)
    sel = list(csv.DictReader(open(os.path.join(args.data_dir, args.selection))))
    out_dir = args.out_dir or os.path.join(args.data_dir, "eval")
    os.makedirs(out_dir, exist_ok=True)

    cm_all = np.zeros((K, K), np.int64)
    cm_group = {}
    blob_lab_total = blob_lab_found = blob_pred_total = blob_pred_real = 0
    per_image = []
    for n, s in enumerate(sel, 1):
        t0 = time.time()
        img_id, group = s["image"], s["group"]
        bgr = cv2.imread(os.path.join(args.data_dir, "images", f"{img_id}.jpg"))
        lab = cv2.imread(os.path.join(args.data_dir, "labels", f"{img_id}_lab.png"), cv2.IMREAD_UNCHANGED)
        if lab.ndim == 3:
            lab = lab[..., 0]
        pred = predict(sess, bgr, args.tile, args.overlap)

        cm = np.bincount(lab.ravel().astype(np.int64) * K + pred.ravel(), minlength=K * K).reshape(K, K)
        cm_all += cm
        cm_group[group] = cm_group.get(group, np.zeros((K, K), np.int64)) + cm

        lab_b, pred_b = blobs(lab == RB), blobs(pred == RB)
        found = sum((pred[b] == RB).mean() >= BLOB_HIT for b in lab_b)
        real = sum((lab[b] == RB).mean() >= BLOB_HIT for b in pred_b)
        blob_lab_total += len(lab_b); blob_lab_found += found
        blob_pred_total += len(pred_b); blob_pred_real += real

        row = {"image": img_id, "group": group,
               "label_blocked_pct": round(100 * (lab == RB).mean(), 2),
               "pred_blocked_pct": round(100 * (pred == RB).mean(), 2),
               "blocked_iou": round(class_metrics(cm, RB)["iou"], 3) if cm[RB].sum() or cm[:, RB].sum() else "",
               "clear_iou": round(class_metrics(cm, RC)["iou"], 3) if cm[RC].sum() or cm[:, RC].sum() else "",
               "label_blobs": len(lab_b), "label_blobs_found": int(found),
               "pred_blobs": len(pred_b), "pred_blobs_real": int(real),
               # raw Road-Blocked pixel counts, for paired before/after comparisons with confidence intervals
               "rb_tp": int(cm[RB, RB]), "rb_fp": int(cm[:, RB].sum() - cm[RB, RB]),
               "rb_fn": int(cm[RB, :].sum() - cm[RB, RB]), "rb_label_as_clear": int(cm[RB, RC]),
               "seconds": round(time.time() - t0, 1)}
        per_image.append(row)
        print(f"[{n}/{len(sel)}] {img_id} ({group}): blocked label {row['label_blocked_pct']}% "
              f"pred {row['pred_blocked_pct']}%  IoU {row['blocked_iou']}  "
              f"blobs found {found}/{len(lab_b)}, real {real}/{len(pred_b)}  ({row['seconds']} s)", flush=True)

        # side-by-side: image | label | prediction
        W = 800; Hs = int(bgr.shape[0] * W / bgr.shape[1])
        pal = np.array(PALETTE_RGB, np.uint8)[:, ::-1]  # BGR
        panels = [cv2.resize(bgr, (W, Hs)),
                  cv2.resize(pal[lab], (W, Hs), interpolation=cv2.INTER_NEAREST),
                  cv2.resize(pal[pred], (W, Hs), interpolation=cv2.INTER_NEAREST)]
        for p, title in zip(panels, ("image", "label", "prediction")):
            cv2.putText(p, title, (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 1, (255, 255, 255), 2)
        cv2.imwrite(os.path.join(out_dir, f"{img_id}_compare.jpg"), np.hstack(panels))

    metrics = {"classes": {names[k]: class_metrics(cm_all, k) for k in range(K)},
               "groups": {g: {names[k]: class_metrics(c, k) for k in (RB, RC, VEH)} for g, c in cm_group.items()},
               "confusion": {
                   "blocked_label_predicted_clear_pct": 100 * cm_all[RB, RC] / max(cm_all[RB].sum(), 1),
                   "clear_label_predicted_blocked_pct": 100 * cm_all[RC, RB] / max(cm_all[RC].sum(), 1)},
               "blobs": {"label_blobs": blob_lab_total, "label_blobs_found": blob_lab_found,
                         "pred_blobs": blob_pred_total, "pred_blobs_real": blob_pred_real,
                         "min_blob_px": MIN_BLOB_PX, "match_threshold": BLOB_HIT},
               "image_level": {
                   "blocked_images_flagged": sum(r["pred_blocked_pct"] > 0.5 for r in per_image if r["group"] not in NEGATIVE_GROUPS),
                   "blocked_images": sum(r["group"] not in NEGATIVE_GROUPS for r in per_image),
                   # all no-blockage images (clear-road controls + hard negatives)
                   "control_images_flagged": sum(r["pred_blocked_pct"] > 0.5 for r in per_image if r["group"] in NEGATIVE_GROUPS),
                   "control_images": sum(r["group"] in NEGATIVE_GROUPS for r in per_image),
                   "by_negative_group": {g: {"flagged": sum(r["pred_blocked_pct"] > 0.5 for r in per_image if r["group"] == g),
                                             "images": sum(r["group"] == g for r in per_image)}
                                         for g in NEGATIVE_GROUPS if any(r["group"] == g for r in per_image)},
                   "flag_threshold_pct": 0.5},
               "mean_iou_present_classes": float(np.mean([class_metrics(cm_all, k)["iou"] for k in range(K) if cm_all[k].sum()])),
               # provenance + cost, for Model Manager properties
               "run_info": {"model_file": os.path.basename(args.model),
                            "model_mb": round(os.path.getsize(args.model) / 1e6, 1),
                            "model_sha256": file_sha256(args.model),
                            "provider": sess.get_providers()[0],
                            "seconds_per_image_mean": round(float(np.mean([r["seconds"] for r in per_image])), 2),
                            "selection": args.selection, "images": len(per_image),
                            "tile": args.tile, "overlap": args.overlap}}
    json.dump(metrics, open(os.path.join(out_dir, "metrics.json"), "w"), indent=2, default=float)
    with open(os.path.join(out_dir, "confusion.csv"), "w", newline="") as f:  # long format for a VA heat map
        w = csv.writer(f); w.writerow(["label_class", "predicted_class", "pixels"])
        for a in range(K):
            for b in range(K):
                w.writerow([names[a], names[b], int(cm_all[a, b])])
    with open(os.path.join(out_dir, "per_image.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(per_image[0].keys())); w.writeheader(); w.writerows(per_image)

    print("\n=== Pixel metrics (all images) ===")
    for k in range(K):
        c = metrics["classes"][names[k]]
        if c["label_px"] or c["pred_px"]:
            print(f"  {names[k]:<28} IoU {c['iou']:.3f}  precision {c['precision']:.3f}  recall {c['recall']:.3f}")
    print(f"  mean IoU (classes present): {metrics['mean_iou_present_classes']:.3f}")
    cf = metrics["confusion"]
    print(f"\nBlocked road labelled pixels predicted as CLEAR road: {cf['blocked_label_predicted_clear_pct']:.1f}%")
    print(f"Clear road labelled pixels predicted as BLOCKED road: {cf['clear_label_predicted_blocked_pct']:.1f}%")
    b = metrics["blobs"]
    print(f"Blockage blobs found: {b['label_blobs_found']}/{b['label_blobs']}   predicted blobs that are real: {b['pred_blobs_real']}/{b['pred_blobs']}")
    il = metrics["image_level"]
    print(f"Images with blockage flagged: {il['blocked_images_flagged']}/{il['blocked_images']}   "
          f"no-blockage images falsely flagged: {il['control_images_flagged']}/{il['control_images']}  "
          + "  ".join(f"[{g}: {v['flagged']}/{v['images']}]" for g, v in il["by_negative_group"].items()))


if __name__ == "__main__":
    main()
