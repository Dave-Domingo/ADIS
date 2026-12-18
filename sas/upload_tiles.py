"""Operator-laptop uploader: photogrammetry tiles -> one self-describing row per tile in CAS (planned ESP feed, ESP not built).

Reads the V-2 tiler output (tile_manifest.csv + tiles/) and the orthophoto it came from, and appends one row per
tile to the global CAS table Public.KL_TILES. Every row carries its own georeference, so a consumer
(a SAS job, or ESP, which was planned and not built) can map pixels to coordinates without the orthophoto:

  map_x = ulx + col * px_size_x        map_y = uly + row * px_size_y      (px_size_y is negative; no rotation)

Columns: tile_id, batch_id, source_raster_id, observed_at, ingested_at, crs, ulx, uly, px_size_x, px_size_y,
tile_size, width, height, valid_fraction, center_lon, center_lat, image_format, image_sha256, image_b64.
image_b64 is the tile file (PNG by default, bit-identical to what local scoring used) as base64 text. A planned ESP
project (not built) would decode it to a blob before the ONNX model reader. Tile pixels are BGR-ordered files written by OpenCV, i.e.
normal images on disk.

Steps: upload a staging table (casManagement uploadTable) -> append into Public.KL_TILES (created and promoted
on first use) -> drop staging -> fetch one row back and compare its SHA-256 with the local file.
Uses the access token cached by the SAS MCP server; never printed.

Usage (from the repo root):
  cv/.venv/Scripts/python.exe sas/upload_tiles.py <tiles_dir> <orthophoto.tif> --observed-at 2026-10-10T14:00:00+00:00
      [--raster-id flightA/site1] [--format png|jpg] [--table KL_TILES] [--reset]
"""

import argparse
import base64
import csv
import datetime as dt
import hashlib
import http.cookiejar
import io
import json
import os
import uuid

import cv2
import rasterio
import requests
from pyproj import Transformer

HOST = os.environ["SAS_VIYA_URL"].rstrip("/")  # your SAS Viya address, e.g. https://<tenant>.engage.sas.com
CAS = f"{HOST}/cas-shared-default-http/cas"
CASLIB = "Public"
MAX_UPLOAD = 90 * 1024 * 1024  # casManagement upload limit is 100 MiB

COLUMNS = ["tile_id", "batch_id", "source_raster_id", "observed_at", "ingested_at", "crs", "ulx", "uly",
           "px_size_x", "px_size_y", "tile_size", "width", "height", "valid_fraction", "center_lon", "center_lat",
           "image_format", "image_sha256", "image_b64"]


def token_headers():
    cred = json.load(open(os.path.expanduser("~/.sas-mcp-server/credentials.json")))["Default"]
    if dt.datetime.fromisoformat(cred["expiry"]) < dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5):
        raise SystemExit("Access token expires within 5 min: run any SAS MCP call first (it refreshes the token).")
    return {"Authorization": f"Bearer {cred['access-token']}"}


def build_rows(tiles_dir, ortho, raster_id, observed_at, fmt, batch_id, ingested_at):
    with rasterio.open(ortho) as src:
        t, crs = src.transform, src.crs
    if t.b != 0 or t.d != 0:
        raise SystemExit("Orthophoto has a rotated geotransform; the per-row georef assumes north-up.")
    epsg = crs.to_epsg()
    to_wgs84 = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    rows, local_hash = [], {}
    for m in csv.DictReader(open(os.path.join(tiles_dir, "tile_manifest.csv"))):
        path = m["path"] if os.path.isabs(m["path"]) else os.path.join(tiles_dir, m["path"])
        if not os.path.exists(path):
            path = os.path.join(tiles_dir, "tiles", os.path.basename(m["path"]))
        if fmt == "png":
            data = open(path, "rb").read()
        else:
            ok, enc = cv2.imencode(".jpg", cv2.imread(path), [cv2.IMWRITE_JPEG_QUALITY, 95])
            data = enc.tobytes()
        x_off, y_off = int(m["x_off"]), int(m["y_off"])
        w, h = int(m["width"]), int(m["height"])
        ulx, uly = t.c + x_off * t.a, t.f + y_off * t.e
        lon, lat = to_wgs84.transform(ulx + w / 2 * t.a, uly + h / 2 * t.e)
        tile_id = f"{raster_id}/{int(m['tile_id']):05d}"
        sha = hashlib.sha256(data).hexdigest()
        local_hash[tile_id] = sha
        img = cv2.imread(path)
        rows.append({"tile_id": tile_id, "batch_id": batch_id, "source_raster_id": raster_id,
                     "observed_at": observed_at, "ingested_at": ingested_at, "crs": f"EPSG:{epsg}",
                     "ulx": round(ulx, 4), "uly": round(uly, 4), "px_size_x": t.a, "px_size_y": t.e,
                     "tile_size": img.shape[1], "width": w, "height": h, "valid_fraction": m["valid_fraction"],
                     "center_lon": round(lon, 7), "center_lat": round(lat, 7), "image_format": fmt,
                     "image_sha256": sha, "image_b64": base64.b64encode(data).decode("ascii")})
    return rows, local_hash


def cas_action(session, sid, action, params):
    r = session.post(f"{CAS}/sessions/{sid}/actions/{action}", json=params)
    r.raise_for_status()
    body = r.json()
    if body.get("disposition", {}).get("severity") == "Error":
        raise SystemExit(f"{action} failed: {body['disposition'].get('formattedStatus')} {body.get('log', '')[-800:]}")
    return body


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("tiles_dir")
    ap.add_argument("orthophoto")
    ap.add_argument("--observed-at", required=True, help="Flight time, ISO 8601 with offset")
    ap.add_argument("--raster-id", help="Source raster id (default: orthophoto file name)")
    ap.add_argument("--format", choices=["png", "jpg"], default="png",
                    help="png = the exact tile files (lossless); jpg = re-encoded q95, ~4x smaller")
    ap.add_argument("--table", default="KL_TILES")
    ap.add_argument("--reset", action="store_true", help="Drop the target table first (fresh demo run)")
    args = ap.parse_args()

    raster_id = args.raster_id or os.path.splitext(os.path.basename(args.orthophoto))[0]
    batch_id = uuid.uuid4().hex[:12]
    ingested_at = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    rows, local_hash = build_rows(args.tiles_dir, args.orthophoto, raster_id, args.observed_at, args.format,
                                  batch_id, ingested_at)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLUMNS, lineterminator="\n")
    w.writeheader(); w.writerows(rows)
    payload = buf.getvalue().encode("utf-8")
    print(f"batch {batch_id}: {len(rows)} tiles from {raster_id}, {len(payload) / 1e6:.1f} MB as {args.format}")
    if len(payload) > MAX_UPLOAD:
        raise SystemExit("Batch exceeds the upload limit: use --format jpg or split the tiles.")

    s = requests.Session(); s.headers.update(token_headers())
    # no cookies: with the gateway's session cookie, bearer-token calls are treated as browser calls (CSRF) -> 403
    s.cookies.set_policy(http.cookiejar.DefaultCookiePolicy(allowed_domains=[]))
    stage = f"KL_TILES_STAGE_{batch_id}".upper()
    r = s.post(f"{HOST}/casManagement/servers/cas-shared-default/caslibs/{CASLIB}/tables",
               data={"tableName": stage, "format": "csv", "containsHeaderRow": "true"},
               files={"file": ("tiles.csv", payload, "text/csv")}, timeout=900)
    if r.status_code >= 300:
        raise SystemExit(f"staging upload failed: HTTP {r.status_code} {r.text[:400]}")
    print(f"staged {r.json().get('rowCount')} rows as {CASLIB}.{stage}")

    sid = s.post(f"{CAS}/sessions").json()["session"]
    try:
        table = args.table.upper()
        if args.reset:
            cas_action(s, sid, "table.dropTable", {"caslib": CASLIB, "name": table, "quiet": True})
            print(f"reset: dropped {CASLIB}.{table}")
        exists = cas_action(s, sid, "table.tableExists", {"caslib": CASLIB, "name": table})["results"]["exists"]
        if exists:  # global table: append in place
            code = f"data {CASLIB}.{table}(append=yes); set {CASLIB}.{stage}; run;"
        else:
            code = f"data {CASLIB}.{table}(promote=yes); set {CASLIB}.{stage}; run;"
        cas_action(s, sid, "datastep.runCode", {"code": code})
        cas_action(s, sid, "table.dropTable", {"caslib": CASLIB, "name": stage, "quiet": True})
        n = cas_action(s, sid, "simple.numRows", {"table": {"caslib": CASLIB, "name": table}})["results"]["numrows"]
        print(f"{'appended to' if exists else 'created'} {CASLIB}.{table}: now {n} rows")

        # verify: fetch this batch back and compare image bytes with the local tiles
        fetched = cas_action(s, sid, "table.fetch", {"table": {"caslib": CASLIB, "name": table,
                                                               "where": f"batch_id='{batch_id}'"},
                                                     "fetchVars": ["tile_id", "image_b64"], "to": len(rows),
                                                     "maxRows": len(rows)})["results"]["Fetch"]
        cols = [c["name"] for c in fetched["schema"]]
        ok = sum(hashlib.sha256(base64.b64decode(r_[cols.index("image_b64")])).hexdigest()
                 == local_hash[r_[cols.index("tile_id")]] for r_ in fetched["rows"])
        print(f"verified {ok}/{len(rows)} tiles byte-identical in CAS")
    finally:
        s.delete(f"{CAS}/sessions/{sid}")


if __name__ == "__main__":
    main()
