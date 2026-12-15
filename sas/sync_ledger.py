"""Sync the field laptop's ADIS ledger with SAS Viya when there is a connection: one record for both.

  pull   adis_ledger.zip from My Folder (what SAS runs and other laptops recorded) -> checked -> merged into
         data/eoc_demo/ledger -> state replayed -> package rewritten (QGIS reloads)
  push   the merged ledger -> adis_ledger.zip in My Folder; the next "ADIS process batch" run in SAS replays it, so
         the CAS tables (KL_OBSTACLES, ...) carry the laptop's flights and reviewer decisions too

Merging is a set union of entries, so it can run any number of times in any order; nothing is lost if two sides
sync at once (the next sync carries whatever the other missed). Offline, the laptop just keeps recording.
Uses the access token cached by the SAS MCP server; never printed.

Demo retakes: "Reset demo.bat" rebuilds this laptop's day as a new history, which a merge refuses (the shared copy
holds the old one). --restart starts the shared record over from this laptop, keeping what other nodes (SAS Viya)
recorded; then run "ADIS process batch" in SAS once so the CAS tables match.

Run from the "SAS Hackathon" folder:  cv/.venv/Scripts/python.exe sas/sync_ledger.py [--pull-only | --restart]
"""

import argparse
import collections
import http.cookiejar
import json
import os
import sys

import requests

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gis"))
import eoc_demo  # noqa: E402
from ledger import Ledger  # noqa: E402  (eoc_demo puts pipeline/ on the path)

HOST = os.environ["SAS_VIYA_URL"].rstrip("/")  # your SAS Viya address, e.g. https://<tenant>.engage.sas.com
NAME = "adis_ledger.zip"
WORK = f"{eoc_demo.ROOT}/ledger_sync"


def session():
    s = requests.Session()
    s.cookies.set_policy(http.cookiejar.DefaultCookiePolicy(allowed_domains=[]))  # gateway cookie -> 403
    tok = json.load(open(os.path.expanduser("~/.sas-mcp-server/credentials.json")))["Default"]["access-token"]
    s.headers["Authorization"] = "Bearer " + tok
    r = s.get(f"{HOST}/folders/folders/@myFolder", timeout=30)
    if r.status_code == 401:
        raise SystemExit("SAS sign-in expired: sign in again through the SAS MCP server, then rerun")
    r.raise_for_status()
    return s, r.json()["id"]


def remote(s, folder):
    items = s.get(f"{HOST}/folders/folders/{folder}/members?limit=500", timeout=30).json()["items"]
    return [m["uri"] for m in items if m["name"] == NAME and m.get("contentType") == "file"]


def summary(led):
    by = collections.Counter((e["node"], e["kind"]) for e in led.entries())
    nodes = sorted({n for n, _ in by})
    return "; ".join(f"{n}: " + ", ".join(f"{by[(n, k)]} {k}" for k in ("batch", "decisions", "run") if by[(n, k)])
                     for n in nodes)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--pull-only", action="store_true")
    ap.add_argument("--restart", action="store_true", help="replace this laptop's history in the shared ledger (demo)")
    a = ap.parse_args()
    os.makedirs(WORK, exist_ok=True)
    s, folder = session()
    uris = remote(s, folder)
    if uris:
        r = s.get(HOST + uris[0] + "/content", timeout=300)
        r.raise_for_status()
        open(f"{WORK}/{NAME}", "wb").write(r.content)
        n = eoc_demo.merge(f"{WORK}/{NAME}", drop_own=a.restart)
        print(f"pull: {n} new entries from SAS Viya" + (" (state replayed, package rewritten)" if n else ""))
    else:
        print("pull: no shared ledger in My Folder yet")
    led = eoc_demo.ledger()
    print("ledger now:", summary(led))
    if a.pull_only:
        return
    led.bundle(f"{WORK}/{NAME}")
    for u in uris:  # replace (and drop stray copies)
        s.delete(HOST + u, timeout=60)
    r = s.post(f"{HOST}/files/files?parentFolderUri=/folders/folders/{folder}",
               headers={"Content-Type": "application/octet-stream", "Content-Disposition": f'attachment; filename="{NAME}"'},
               data=open(f"{WORK}/{NAME}", "rb").read(), timeout=300)
    r.raise_for_status()
    print(f"push: {len(led.entries())} entries -> My Folder/{NAME} "
          f"({os.path.getsize(f'{WORK}/{NAME}') / 1e6:.1f} MB); the next ADIS process batch in SAS replays them")


if __name__ == "__main__":
    main()
