"""Collect before/after metrics for the three registered models into one long-format CSV (Phase 6).

The same file feeds Model Manager properties (register_models.py) and the CAS table behind the VA report.
Rows: model, dataset, metric, value. Datasets: test_v1 (60 unseen test images, headline) and val_all
(449 validation images, real class balance). B3 was only evaluated on val (test is reserved for the champion, D19).

Run from the "SAS Hackathon" folder:  cv/.venv/Scripts/python.exe sas/build_model_metrics.py
"""

import csv
import hashlib
import json
import os

import onnx

B = "cv/benchmarks"
OUT = "sas/data/model_metrics.csv"

MODELS = {
    "baseline": {
        "label": "Public RescueNet SegFormer (rbh227, 64M params)",
        "onnx": "cv/models/rescuenet-segformer/segformer_1024x1024.onnx",
        "metrics": {"test_v1": f"{B}/baseline_rbh227_segformer_v1/metrics.json",
                    "val_all": f"{B}/baseline_rbh227_val_all/metrics.json"},
    },
    "champion": {
        "label": "ADIS SegFormer-B2 run 1b ep7 (k=2, fp16)",
        "onnx": "cv/models/keylucent-b2-run1b-ep07/segformer_1024x1024_fp16.onnx",
        "metrics": {"test_v1": f"{B}/champion_b2r1b_ep07_fp16_test_v1/metrics.json",
                    "val_all": f"{B}/champion_b2r1b_ep07_fp16_val_all/metrics.json"},
    },
    "challenger_b3": {
        "label": "ADIS SegFormer-B3 balanced ep27 (k=2)",
        "onnx": "cv/models/adis-b3-balanced-ep27/segformer_1024x1024_fp16.onnx",
        "selection_row": "cv/runs/b3_cityscapes_balanced/selection/paired_winner.json",
    },
}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def onnx_params(path):
    m = onnx.load(path, load_external_data=False)
    n = 0
    for t in m.graph.initializer:
        k = 1
        for d in t.dims:
            k *= d
        n += k
    return n


def from_metrics_json(path):
    d = json.load(open(path))
    rb = d["classes"]["Road-Blocked"]
    bl, il = d["blobs"], d["image_level"]
    found, labelled = bl["label_blobs_found"], bl["label_blobs"]
    neg_flag, neg = il["control_images_flagged"], il["control_images"]
    out = {
        "rb_iou": rb["iou"], "rb_precision": rb["precision"], "rb_recall": rb["recall"],
        "blockages_found": found, "blockages_labelled": labelled, "blockage_detection_rate": found / labelled,
        "flagged_blobs": bl["pred_blobs"], "flagged_blobs_real": bl["pred_blobs_real"],
        "flagged_blobs_real_rate": bl["pred_blobs_real"] / bl["pred_blobs"],
        "no_blockage_images_flagged": neg_flag, "no_blockage_images": neg, "false_alarm_rate": neg_flag / neg,
        "road_clear_iou": d["classes"]["Road-Clear"]["iou"], "vehicle_iou": d["classes"]["Vehicle"]["iou"],
        "mean_iou": d["mean_iou_present_classes"],
    }
    if d.get("confusion"):
        out["blocked_called_clear_pct"] = d["confusion"]["blocked_label_predicted_clear_pct"]
    if d.get("run_info"):
        out["seconds_per_image"] = d["run_info"]["seconds_per_image_mean"]
    return out


def from_selection_row(path, factor=2):
    r = next(x for x in json.load(open(path))["results"] if x["factor"] == factor)
    return {
        "rb_iou": r["rb_iou"], "rb_precision": r["rb_precision"], "rb_recall": r["rb_recall"],
        "blockages_found": r["blockages_found"], "blockages_labelled": r["blockages_labelled"],
        "blockage_detection_rate": r["blockages_found"] / r["blockages_labelled"],
        "flagged_blobs": r["pred_blobs"], "flagged_blobs_real": r["pred_blobs_real"],
        "flagged_blobs_real_rate": r["pred_blobs_real"] / r["pred_blobs"],
        "no_blockage_images_flagged": r["negative_images_flagged"], "no_blockage_images": r["negative_images"],
        "false_alarm_rate": r["negative_images_flagged"] / r["negative_images"],
        "road_clear_iou": r["rc_iou"], "vehicle_iou": r["veh_iou"],
    }


def main():
    rows, info = [], {}
    for key, m in MODELS.items():
        if m["onnx"]:
            info[key] = {"onnx_sha256": sha256(m["onnx"]), "onnx_mb": round(os.path.getsize(m["onnx"]) / 1e6, 1),
                         "parameters": onnx_params(m["onnx"])}
        for ds, path in m.get("metrics", {}).items():
            for k, v in from_metrics_json(path).items():
                rows.append([key, m["label"], ds, k, v])
        if m.get("selection_row"):
            for k, v in from_selection_row(m["selection_row"]).items():
                rows.append([key, m["label"], "val_all", k, v])
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["model", "model_label", "dataset", "metric", "value"])
        w.writerows(rows)
    json.dump(info, open("sas/data/model_files.json", "w"), indent=2)
    print(f"{len(rows)} rows -> {OUT}; file info -> sas/data/model_files.json")
    print(json.dumps(info, indent=2))


if __name__ == "__main__":
    main()
