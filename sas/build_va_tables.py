"""Build the CAS tables behind the VA before/after report (Phase 6).

  sas/data/kl_model_comparison.csv : one row per model x dataset (wide), headline metrics as percentages
  sas/data/kl_training_history.csv : one row per training epoch for run 1, run 1b and B3

Run 1 was validated on val-fast (163 images, blockage-heavy) and run 1b / B3 on full val (449 images), so
`val_set` is kept on every row: only compare curves within the same val_set.
Run after build_model_metrics.py:  cv/.venv/Scripts/python.exe sas/build_va_tables.py
"""

import csv

import pandas as pd

long = pd.read_csv("sas/data/model_metrics.csv")
wide = long.pivot_table(index=["model", "model_label", "dataset"], columns="metric", values="value").reset_index()
for c in ["blockage_detection_rate", "false_alarm_rate", "flagged_blobs_real_rate", "rb_iou", "rb_precision",
          "rb_recall", "road_clear_iou", "vehicle_iou", "mean_iou"]:
    if c in wide:
        wide[c + "_pct"] = (wide[c] * 100).round(1)
# short labels: VA truncates long category names on chart axes
wide["model_label"] = wide["model"].map({"baseline": "Baseline (public, 64M)", "champion": "Champion (ADIS B2, 27M)",
                                         "challenger_b3": "Challenger (ADIS B3, 47M)"})
wide["dataset_label"] = wide["dataset"].map({"test_v1": "Unseen test (60 images)", "val_all": "Validation (449 images)"})
wide["model_order"] = wide["model"].map({"baseline": 1, "champion": 2, "challenger_b3": 3})
wide.to_csv("sas/data/kl_model_comparison.csv", index=False, quoting=csv.QUOTE_NONNUMERIC)

RUNS = [("b2_cityscapes_rb3", "B2 run 1 (from Cityscapes)", "val_fast_163"),
        ("b2_run1b_rebalance", "B2 run 1b (champion line)", "val_all_449"),
        ("b3_cityscapes_balanced", "B3 challenger", "val_all_449")]
parts, offset = [], 0.0
for run, label, val_set in RUNS:
    d = pd.read_csv(f"cv/runs/{run}/metrics.csv")
    d.insert(0, "run", run); d.insert(1, "run_label", label); d.insert(2, "val_set", val_set)
    d["detection_rate_pct"] = (100 * d["blockages_found"] / d["blockages_labelled"]).round(1)
    d["false_alarm_rate_pct"] = (100 * d["negative_images_flagged"] / d["negative_images"]).round(1)
    d["rb_iou_pct"] = (100 * d["rb_iou"]).round(1)
    # cumulative GPU hours along the champion's lineage (run 1b continues from run 1)
    if run == "b2_run1b_rebalance":
        d["gpu_hours_lineage"] = d["gpu_hours"] + offset
    else:
        d["gpu_hours_lineage"] = d["gpu_hours"]
    if run == "b2_cityscapes_rb3":
        offset = float(d["gpu_hours"].max())
    parts.append(d)
pd.concat(parts).to_csv("sas/data/kl_training_history.csv", index=False)
print(wide[["model", "dataset", "blockage_detection_rate_pct", "false_alarm_rate_pct", "rb_iou_pct"]].to_string(index=False))
print("training history rows:", sum(len(p) for p in parts))

# One table per VA view: report controls can't be wired through the API, so views are split by table.
wide[wide["dataset"] == "test_v1"].to_csv("sas/data/kl_compare_test.csv", index=False, quoting=csv.QUOTE_NONNUMERIC)
wide[wide["dataset"] == "val_all"].to_csv("sas/data/kl_compare_val.csv", index=False, quoting=csv.QUOTE_NONNUMERIC)
hist = pd.concat(parts)
hist[hist["val_set"] == "val_all_449"].to_csv("sas/data/kl_train_fullval.csv", index=False)
