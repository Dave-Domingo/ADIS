"""Register the baseline, champion and B3 challenger in SAS Model Manager (Phase 6, D11).

One project, three models. Each model carries the headline metrics (from sas/data/model_metrics.csv) and
lineage as custom properties. The champion's fp16 ONNX, labels and export info are uploaded as files;
baseline and B3 are registered as records with SHA-256 fingerprints (B3 has no ONNX export, D19).
Idempotent: reuses the project and skips models that already exist by name.

Uses the access token cached by the SAS MCP server (~/.sas-mcp-server/credentials.json); it is never printed.
Run from the repo root:  cv/.venv/Scripts/python.exe sas/register_models.py
"""

import csv
import datetime as dt
import json
import os
import re

import pandas as pd
import requests

HOST = os.environ["SAS_VIYA_URL"].rstrip("/")  # your SAS Viya address, e.g. https://<tenant>.engage.sas.com
PROJECT = "ADIS - Road Blockage Segmentation"
M = "cv/models/keylucent-b2-run1b-ep07"

cred = json.load(open(os.path.expanduser("~/.sas-mcp-server/credentials.json")))["Default"]
if dt.datetime.fromisoformat(cred["expiry"]) < dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5):
    raise SystemExit("Access token expires within 5 min: run any SAS MCP call first (it refreshes the token).")
H = {"Authorization": f"Bearer {cred['access-token']}"}
JSON_MODEL = {**H, "Content-Type": "application/vnd.sas.models.model+json"}

metrics = {}
for r in csv.DictReader(open("sas/data/model_metrics.csv")):
    metrics.setdefault(r["model"], {})[f"{r['dataset']}_{r['metric']}"] = float(r["value"])
files = json.load(open("sas/data/model_files.json"))
b2r1 = json.load(open("cv/runs/b2_cityscapes_rb3/summary.json"))
b2r1b = json.load(open("cv/runs/b2_run1b_rebalance/summary.json"))
b3 = json.load(open("cv/runs/b3_cityscapes_balanced/summary.json"))


SPEED = pd.read_csv("cv/benchmarks/speed_same_session.csv").set_index("model")  # cv/time_models.py, one session


def sec_per_image(key):
    """Mean scoring time per 4000x3000 test image, laptop GPU (RTX 5070 Ti, ONNX Runtime CUDA), same 60 images."""
    return round(float(SPEED.loc[key, "sec_mean"]), 2)

HEADLINE = ["blockage_detection_rate", "false_alarm_rate", "blocked_called_clear_pct", "rb_iou",
            "rb_precision", "rb_recall", "flagged_blobs_real_rate", "road_clear_iou", "vehicle_iou"]

MODELS = [
    {"key": "baseline", "name": "Baseline - public RescueNet SegFormer (rbh227)", "algorithm": "SegFormer (64M params)",
     "description": "Before: public RescueNet SegFormer from Hugging Face (rbh227/rescuenet-segformer, no model card). "
                    "Frozen benchmark baseline.",
     "lineage": {"source": "huggingface.co/rbh227/rescuenet-segformer", "onnx_sha256": files["baseline"]["onnx_sha256"],
                 "onnx_mb": files["baseline"]["onnx_mb"], "parameters": files["baseline"]["parameters"],
                 "sec_per_image": sec_per_image("baseline"),
                 "role": "baseline"}},
    {"key": "champion", "name": "Champion - ADIS SegFormer-B2 run1b ep7", "algorithm": "SegFormer-B2 (27M params)",
     "description": "After: fine-tuned by the team from NVIDIA SegFormer-B2 Cityscapes on RescueNet (run 1 + run 1b), "
                    "Road-Blocked threshold k=2 folded into the ONNX; fp16. Scored by ONNX Runtime on the PC (offline) or the ADIS "
                    "process batch on CAS (connected). ESP scoring was planned and not built.",
     "upload": [(f"{M}/segformer_1024x1024_fp16.onnx", "scoreResource"), (f"{M}/labels.txt", "scoreResource"),
                (f"{M}/export_info.json", "documentation")],
     "lineage": {"init_weights": b2r1["init_weights"], "init_license": b2r1["init_license"],
                 "training_data": b2r1b["training_data"], "gpu_hours_total": round(b2r1["gpu_hours"] + b2r1b["gpu_hours"], 2),
                 "epochs": f"{b2r1['epochs']} + {b2r1b['epochs']}", "parameters": files["champion"]["parameters"],
                 "onnx_sha256": files["champion"]["onnx_sha256"], "onnx_mb": files["champion"]["onnx_mb"],
                 "sec_per_image": sec_per_image("champion"),
                 "code_sha256": b2r1b["code_sha256"], "config_sha256": b2r1b["config_sha256"],
                 "torch": b2r1b["torch"], "gpu": b2r1b["gpu"], "rb_threshold_k": 2, "role": "champion"}},
    {"key": "challenger_b3", "name": "Challenger - ADIS SegFormer-B3 ep27", "algorithm": "SegFormer-B3 (47M params)",
     "description": "Challenger: larger B3 trained with the balanced recipe. Did not beat the champion on validation "
                    "(difference not significant, D19), so model size is not the bottleneck. Exported to ONNX (fp16) "
                    "for size and speed comparison; not run on the test set (reserved for the champion).",
     "lineage": {"init_weights": b3["init_weights"], "init_license": b3["init_license"],
                 "training_data": b3["training_data"], "gpu_hours_total": round(b3["gpu_hours"], 2),
                 "epochs": b3["epochs"], "parameters": b3["model_parameters"], "code_sha256": b3["code_sha256"],
                 "onnx_sha256": files["challenger_b3"]["onnx_sha256"], "onnx_mb": files["challenger_b3"]["onnx_mb"],
                 "sec_per_image": sec_per_image("challenger_b3"),
                 "rb_threshold_k": 2, "role": "challenger"}},
]


# readable property names (shown in Model Manager > Properties > User-Defined); rates shown as percentages
METRIC_NAMES = {"blockage_detection_rate": "Blockages found", "blocked_called_clear_pct": "Blocked road called clear",
                "false_alarm_rate": "False alarms on clean images", "flagged_blobs_real_rate": "Flagged areas that are real",
                "rb_iou": "Blocked-road overlap (IoU)", "rb_precision": "Blocked-road precision",
                "rb_recall": "Blocked-road recall", "road_clear_iou": "Clear-road overlap (IoU)",
                "vehicle_iou": "Vehicle overlap (IoU)"}
DATASET_NAMES = {"test_v1": "unseen test, 60 images", "val_all": "validation, 449 images"}
LINEAGE_NAMES = {"source": "Source", "role": "Role", "init_weights": "Starting weights",
                 "init_license": "Starting-weights license", "training_data": "Training data",
                 "gpu_hours_total": "GPU hours to train", "epochs": "Training epochs", "parameters": "Parameters",
                 "onnx_sha256": "Model file SHA-256", "onnx_mb": "Model file size (MB)",
                 "code_sha256": "Training code SHA-256", "config_sha256": "Training config SHA-256",
                 "torch": "PyTorch version", "gpu": "Training GPU", "rb_threshold_k": "Blocked-road decision threshold (k)",
                 "sec_per_image": "Seconds per image - laptop GPU 4000x3000 px"}


def clean(name):
    """Model Manager property names allow letters, digits, spaces, _ - . only."""
    return re.sub(r" +", " ", re.sub(r"[^\w \-.]", "", name)).strip()


def props(m):
    out = []
    for ds in DATASET_NAMES:  # headline metrics first, test before validation
        for key, label in METRIC_NAMES.items():
            v = metrics.get(m["key"], {}).get(f"{ds}_{key}")
            if v is None:
                continue
            pct = v if key.endswith("_pct") else 100 * v
            out.append({"name": clean(f"{label} percent - {DATASET_NAMES[ds]}"), "value": f"{pct:.1f}", "type": "numeric"})
    for k, v in m["lineage"].items():
        num = isinstance(v, (int, float))
        out.append({"name": clean(LINEAGE_NAMES.get(k, k)), "value": str(v), "type": "numeric" if num else "string"})
    return out


def main():
    repo = requests.get(f"{HOST}/modelRepository/repositories?filter=eq(name,'Public')", headers=H).json()["items"][0]
    found = requests.get(f"{HOST}/modelRepository/projects?filter=eq(name,'{PROJECT}')", headers=H).json()["items"]
    if found:
        proj = found[0]
        print("project exists:", proj["id"])
    else:
        r = requests.post(f"{HOST}/modelRepository/projects",
                          headers={**H, "Content-Type": "application/vnd.sas.models.project+json"},
                          json={"name": PROJECT, "repositoryId": repo["id"], "folderId": repo["folderId"],
                                "function": "classification",
                                "description": "Semantic segmentation of post-disaster drone imagery (RescueNet classes). "
                                               "Headline: blockage detection rate and false-alarm rate. ADIS, SAS Hackathon 2026."})
        r.raise_for_status(); proj = r.json()
        print("project created:", proj["id"])

    existing = {m["name"]: m for m in requests.get(f"{HOST}/modelRepository/projects/{proj['id']}/models?limit=50",
                                                    headers=H).json().get("items", [])}
    ids = {}
    for m in MODELS:
        if m["name"] in existing:
            ids[m["key"]] = existing[m["name"]]["id"]
            print("model exists:", m["name"]); continue
        r = requests.post(f"{HOST}/modelRepository/models", headers=JSON_MODEL,
                          json={"name": m["name"], "projectId": proj["id"], "function": "classification",
                                "tool": "Python 3", "toolVersion": "3.14", "algorithm": m["algorithm"],
                                "modeler": "ADIS team", "description": m["description"], "properties": props(m)})
        if r.status_code >= 300:
            print("create failed:", m["name"], r.status_code, r.text[:400]); r.raise_for_status()
        body = r.json()
        ids[m["key"]] = (body["items"][0] if "items" in body else body)["id"]  # project models POST returns a collection
        print(f"model created: {m['name']} ({len(props(m))} properties)")
        for path, role in m.get("upload", []):
            with open(path, "rb") as f:
                up = requests.post(f"{HOST}/modelRepository/models/{ids[m['key']]}/contents", headers=H,
                                   files={"files": (os.path.basename(path), f, "application/octet-stream")},
                                   data={"role": role}, timeout=900)
            print(f"  upload {os.path.basename(path)}: HTTP {up.status_code}", up.text[:200] if up.status_code >= 300 else "")

    # champion / challenger flags (best effort: the API may require project variables first)
    r = requests.post(f"{HOST}/modelRepository/projects/{proj['id']}/champion?modelId={ids['champion']}", headers=H)
    print("set champion:", r.status_code, r.text[:300] if r.status_code >= 300 else "")
    r = requests.post(f"{HOST}/modelRepository/projects/{proj['id']}/challengers?modelId={ids['challenger_b3']}", headers=H)
    print("set challenger:", r.status_code, r.text[:300] if r.status_code >= 300 else "")

    for key, mid in ids.items():
        items = requests.get(f"{HOST}/modelRepository/models/{mid}/contents", headers=H).json().get("items", [])
        print(f"{key}: files {[i['name'] for i in items]}")
    json.dump({"project_id": proj["id"], "models": ids}, open("sas/data/mm_ids.json", "w"), indent=2)
    print(f"Model Manager: {HOST}/SASModelManager/  (project '{PROJECT}')")


if __name__ == "__main__":
    main()
