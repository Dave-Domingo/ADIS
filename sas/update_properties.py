"""Rewrite the registered models' descriptions and user-defined properties from register_models.py (readable names,
percentages). Run after changing MODELS / props() there; models are matched by key via sas/data/mm_ids.json.

Run from the "SAS Hackathon" folder:  cv/.venv/Scripts/python.exe sas/update_properties.py
"""

import json
import sys

import requests

sys.path.insert(0, "sas")
import register_models as rm  # noqa: E402  (reads metrics, token and lineage at import)


def main():
    ids = json.load(open("sas/data/mm_ids.json"))
    for m in rm.MODELS:
        url = f"{rm.HOST}/modelRepository/models/{ids['models'][m['key']]}"
        r = requests.get(url, headers=rm.H)
        r.raise_for_status()
        o = r.json()
        o["properties"] = rm.props(m)
        o["description"] = m["description"]
        u = requests.put(url, headers={**rm.JSON_MODEL, "If-Match": r.headers["ETag"]}, json=o)
        print(f"{o['name']}: HTTP {u.status_code}, {len(o['properties'])} properties", u.text[:200] if u.status_code >= 300 else "")


if __name__ == "__main__":
    main()
