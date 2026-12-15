"""Add the ONNX I/O as project variables, then flag champion and challenger in Model Manager (Phase 6).

Model Manager requires project output variables before a champion can be set. Variables mirror the ONNX
contract (export_info.json): input `images`, outputs `class_map` (class id per pixel) and `confidence`.
Run after register_models.py:  cv/.venv/Scripts/python.exe sas/set_champion.py
"""

import json
import os

import requests

HOST = os.environ["SAS_VIYA_URL"].rstrip("/")  # your SAS Viya address, e.g. https://<tenant>.engage.sas.com
H = {"Authorization": f"Bearer {json.load(open(os.path.expanduser('~/.sas-mcp-server/credentials.json')))['Default']['access-token']}"}
ids = json.load(open("sas/data/mm_ids.json"))
P = f"{HOST}/modelRepository/projects/{ids['project_id']}"

VARS = [{"name": "images", "role": "input", "type": "string", "level": "nominal",
         "description": "RGB tile float32 [1,3,1024,1024], 0-1"},
        {"name": "class_map", "role": "output", "type": "decimal", "level": "nominal",
         "description": "Class id per pixel (8 = Road-Blocked)"},
        {"name": "confidence", "role": "output", "type": "decimal", "level": "interval",
         "description": "Winning-class probability per pixel"}]

r = requests.get(P, headers=H); r.raise_for_status()
proj = r.json()
if not any(v.get("role") == "output" for v in proj.get("variables", [])):
    proj["variables"] = VARS
    proj.setdefault("targetLevel", "nominal")
    proj.setdefault("targetVariable", "class_map")
    u = requests.put(P, headers={**H, "Content-Type": "application/vnd.sas.models.project+json", "If-Match": r.headers["ETag"]},
                     json=proj)
    print("project variables:", u.status_code, u.text[:300] if u.status_code >= 300 else "")
for mid in ids["models"].values():  # models must carry the same variables (project vars ⊆ champion outputs)
    mu = f"{HOST}/modelRepository/models/{mid}"
    r = requests.get(mu, headers=H); m = r.json()
    if not m.get("outputVariables"):
        m["inputVariables"] = [v for v in VARS if v["role"] == "input"]
        m["outputVariables"] = [v for v in VARS if v["role"] == "output"]
        u = requests.put(mu, headers={**H, "Content-Type": "application/vnd.sas.models.model+json", "If-Match": r.headers["ETag"]},
                         json=m)
        print(f"variables on {m['name']}:", u.status_code, u.text[:200] if u.status_code >= 300 else "")
r = requests.post(f"{P}/champion?modelId={ids['models']['champion']}", headers=H)
print("set champion:", r.status_code, r.text[:300] if r.status_code >= 300 else "")
r = requests.post(f"{P}/challengers?modelId={ids['models']['challenger_b3']}", headers=H)
print("set challenger:", r.status_code, r.text[:300] if r.status_code >= 300 else "")
for m in requests.get(f"{P}/models", headers=H).json()["items"]:
    print(f"  {m['name']}: role={m.get('role')}")
