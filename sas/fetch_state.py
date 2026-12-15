"""Download the obstacle state the SAS batch saved to My Folder (adis_state.gpkg), so the field laptop continues from
the same state offline: same obstacles, same IDs, same audit trail.

Run from the "SAS Hackathon" folder:  cv/.venv/Scripts/python.exe sas/fetch_state.py [out.gpkg]
"""

import http.cookiejar
import json
import os
import sys

import requests

HOST = os.environ["SAS_VIYA_URL"].rstrip("/")  # your SAS Viya address, e.g. https://<tenant>.engage.sas.com
NAME = "adis_state.gpkg"


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else "data/eoc_demo/state.gpkg"
    s = requests.Session()
    s.cookies.set_policy(http.cookiejar.DefaultCookiePolicy(allowed_domains=[]))  # gateway cookie -> 403
    s.headers["Authorization"] = "Bearer " + json.load(open(os.path.expanduser("~/.sas-mcp-server/credentials.json")))["Default"]["access-token"]
    folder = s.get(f"{HOST}/folders/folders/@myFolder").json()["id"]
    items = s.get(f"{HOST}/folders/folders/{folder}/members?limit=500").json()["items"]
    uri = next(m["uri"] for m in items if m["name"] == NAME)
    r = s.get(f"{HOST}{uri}/content")
    r.raise_for_status()
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    open(out, "wb").write(r.content)
    print(f"{NAME} -> {out} ({len(r.content) / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
