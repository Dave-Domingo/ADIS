"""Copy the ADIS batch code into the caller's SAS Content "My Folder" (replacing files with the same name), so
"ADIS process batch.sas" and the Python it runs on CAS stay in step with the repo.

Run from the "SAS Hackathon" folder:  cv/.venv/Scripts/python.exe sas/sync_my_folder.py
"""

import http.cookiejar
import json
import os

import requests

HOST = os.environ["SAS_VIYA_URL"].rstrip("/")  # your SAS Viya address, e.g. https://<tenant>.engage.sas.com
FILES = [("ADIS process batch.sas", "sas/ADIS process batch.sas"), ("adis_process_batch.py", "sas/adis_process_batch.py"),
         ("score_tiles_seg.py", "cv/score_tiles_seg.py"), ("ort_util.py", "cv/ort_util.py"),
         ("mask_to_features.py", "cv/mask_to_features.py"), ("consolidate.py", "pipeline/consolidate.py"), ("ledger.py", "pipeline/ledger.py"),
         ("panama_city_streets.geojson", "data/network/panama_city/links.geojson"),
         ("ADIS network impact.sas", "network/network_impact.sas")]


def main():
    s = requests.Session()
    s.cookies.set_policy(http.cookiejar.DefaultCookiePolicy(allowed_domains=[]))  # gateway cookie -> 403
    s.headers["Authorization"] = "Bearer " + json.load(open(os.path.expanduser("~/.sas-mcp-server/credentials.json")))["Default"]["access-token"]
    folder = s.get(f"{HOST}/folders/folders/@myFolder").json()["id"]
    members = s.get(f"{HOST}/folders/folders/{folder}/members?limit=500").json()["items"]
    for name, path in FILES:
        for m in members:
            if m["name"] == name and m.get("contentType") == "file":
                s.delete(HOST + m["uri"])  # drop older copies (and their folder references)
        r = s.post(f"{HOST}/files/files?parentFolderUri=/folders/folders/{folder}",
                   headers={"Content-Type": "text/plain", "Content-Disposition": f'attachment; filename="{name}"'},
                   data=open(path, "rb").read())
        print(f"{name}: HTTP {r.status_code}")
    names = [m["name"] for m in s.get(f"{HOST}/folders/folders/{folder}/members?limit=500").json()["items"]]
    dup = {n for n in names if names.count(n) > 1}
    print("My Folder:", sorted(set(names)), "| duplicates:", sorted(dup) or "none")


if __name__ == "__main__":
    main()
