"""V-4 Pixel -> map: turn tile-local detections into georeferenced report records.

Steps:
  1. tile-local px + tile offset -> full-raster px  (tile_manifest.csv)
  2. merge duplicates from overlapping tiles (same class, intersection/smaller-box >= 0.5)
  3. full-raster px -> map coords via the GeoTIFF geotransform -> WGS84
  4. write report records (docs/stage_contracts.md §2.1 "Related table: reports")

Outputs (in <tiling_dir>):
  reports.csv          report records, channel = vision
  detections.geojson   box polygons in WGS84 with properties (open in QGIS. Other GIS such as ArcGIS should read it, untested.)
  preview.png          downscaled orthophoto with boxes, for visual review

Usage:
  python detections_to_map.py <tiling_dir> <orthophoto.tif> [--odm-dir <odm dataset dir>]
"""

import argparse
import csv
import datetime as dt
import json
import os
import uuid

import cv2
import numpy as np
import rasterio
from pyproj import Transformer

# Provisional COCO -> obstacle vocabulary mapping (§2.3). Road overlap is NOT checked yet.
TYPE_MAP = {"car": "vehicle_on_road", "truck": "vehicle_on_road", "bus": "vehicle_on_road",
            "motorcycle": "vehicle_on_road",
            # RescueNet segmentation classes
            "Vehicle": "vehicle_on_road", "Road-Blocked": "road_blocked"}
DEFAULT_PASSABILITY = {"vehicle_on_road": "partial", "road_blocked": "blocked"}
GPS_FLOOR_M = 3.0  # consumer GNSS absolute accuracy without GCPs; ODM ce90 only measures fit


def merge_overlaps(dets, thresh=0.5):
    """Greedy per-class merge on intersection-over-smaller-area; keeps the highest score."""
    dets = sorted(dets, key=lambda d: -d["score"])
    kept = []
    for d in dets:
        dup = False
        for k in kept:
            if k["label"] != d["label"]:
                continue
            ix = max(0, min(d["X2"], k["X2"]) - max(d["X1"], k["X1"]))
            iy = max(0, min(d["Y2"], k["Y2"]) - max(d["Y1"], k["Y1"]))
            smaller = min((d["X2"] - d["X1"]) * (d["Y2"] - d["Y1"]), (k["X2"] - k["X1"]) * (k["Y2"] - k["Y1"]))
            if smaller > 0 and ix * iy / smaller >= thresh:
                dup = True
                k["merged_from"] += 1
                break
        if not dup:
            d["merged_from"] = 1
            kept.append(d)
    return kept


def odm_metadata(odm_dir):
    """Capture time window and horizontal accuracy from ODM report outputs, if present."""
    observed_at, ce90 = None, None
    shots = os.path.join(odm_dir, "odm_report", "shots.geojson") if odm_dir else None
    stats = os.path.join(odm_dir, "odm_report", "stats.json") if odm_dir else None
    if shots and os.path.exists(shots):
        times = [f["properties"]["capture_time"] for f in json.load(open(shots))["features"]]
        observed_at = dt.datetime.fromtimestamp(min(times), dt.timezone.utc).isoformat(timespec="seconds")
    if stats and os.path.exists(stats):
        ce90 = json.load(open(stats)).get("gps_errors", {}).get("ce90")
    return observed_at, ce90


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("tiling_dir")
    ap.add_argument("raster")
    ap.add_argument("--odm-dir", help="ODM dataset folder (for capture time + GPS error)")
    ap.add_argument("--min-score", type=float, default=0.0)
    args = ap.parse_args()

    with open(os.path.join(args.tiling_dir, "tile_manifest.csv"), newline="") as f:
        tiles = {r["tile_id"]: r for r in csv.DictReader(f)}
    with open(os.path.join(args.tiling_dir, "detections.csv"), newline="") as f:
        raw = [r for r in csv.DictReader(f) if float(r["score"]) >= args.min_score]

    # 1. tile-local -> full-raster pixels
    dets = []
    for r in raw:
        t = tiles[r["tile_id"]]
        X1 = int(t["x_off"]) + float(r["x"]); Y1 = int(t["y_off"]) + float(r["y"])
        d = {**r, "score": float(r["score"]), "source_raster_id": t["source_raster_id"],
             "X1": X1, "Y1": Y1, "X2": X1 + float(r["w"]), "Y2": Y1 + float(r["h"])}
        if r.get("centroid_x"):  # segmentation blobs: use the true centroid, not the box center
            d["CX"] = int(t["x_off"]) + float(r["centroid_x"])
            d["CY"] = int(t["y_off"]) + float(r["centroid_y"])
        dets.append(d)
    # 2. de-duplicate across tile overlaps
    dets = merge_overlaps(dets)

    observed_at, ce90 = odm_metadata(args.odm_dir)
    uncertainty = round(max(ce90 or 0.0, GPS_FLOOR_M), 2)
    received_at = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")

    with rasterio.open(args.raster) as ds:
        T, crs = ds.transform, ds.crs
        to_wgs84 = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
        cell_x, cell_y = abs(T.a), abs(T.e)
        # downscaled preview
        scale = 1600 / max(ds.width, ds.height)
        rgb = ds.read([1, 2, 3], out_shape=(3, int(ds.height * scale), int(ds.width * scale)))
    preview = cv2.cvtColor(np.transpose(rgb, (1, 2, 0)).copy(), cv2.COLOR_RGB2BGR)

    reports, features = [], []
    for n, d in enumerate(dets):
        # 3. full-raster px -> map -> WGS84 (rasterio Affine: (col, row) -> (x, y))
        corners = [T * (d["X1"], d["Y1"]), T * (d["X2"], d["Y1"]), T * (d["X2"], d["Y2"]), T * (d["X1"], d["Y2"])]
        cx, cy = T * (d.get("CX", (d["X1"] + d["X2"]) / 2), d.get("CY", (d["Y1"] + d["Y2"]) / 2))
        lon, lat = to_wgs84.transform(cx, cy)
        ring = [list(to_wgs84.transform(x, y)) for x, y in corners]
        ring.append(ring[0])
        w_m = (d["X2"] - d["X1"]) * cell_x
        h_m = (d["Y2"] - d["Y1"]) * cell_y
        type_guess = TYPE_MAP.get(d["label"], "other")

        # 4. report record (§2.1)
        rep = {"report_id": str(uuid.uuid4()), "obstacle_id": "", "channel": "vision",
               "source_id": d["source_raster_id"], "received_at": received_at,
               "observed_at": observed_at or "", "type_guess": type_guess, "cause_guess": "unknown",
               "passability_guess": DEFAULT_PASSABILITY.get(type_guess, "unknown"),
               "lon": round(lon, 7), "lat": round(lat, 7), "map_x": round(cx, 2), "map_y": round(cy, 2),
               "map_crs": crs.to_string(), "location_uncertainty_m": uncertainty,
               "extraction_confidence": d["score"],
               "evidence_ref": f"{d['source_raster_id']}#px={d['X1']:.0f},{d['Y1']:.0f},{d['X2']:.0f},{d['Y2']:.0f}",
               "model_or_parser_version": f"{d['model_name']}@{d['model_version']}",
               # smoke-test diagnostics (not part of the contract)
               "raw_label": d["label"], "box_w_m": round(w_m, 2), "box_h_m": round(h_m, 2),
               "tiles_merged": d["merged_from"],
               "area_m2": round(float(d["area_px"]) * cell_x * cell_y, 2) if d.get("area_px") else "",
               "road_contact": d.get("road_contact", "")}
        reports.append(rep)
        features.append({"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [ring]},
                         "properties": {k: rep[k] for k in ("report_id", "raw_label", "type_guess",
                                                            "extraction_confidence", "box_w_m", "box_h_m")}})

        p1 = (int(d["X1"] * scale), int(d["Y1"] * scale)); p2 = (int(d["X2"] * scale), int(d["Y2"] * scale))
        color = (0, 0, 255) if type_guess != "other" else (255, 200, 0)
        cv2.rectangle(preview, p1, p2, color, 2)
        cv2.putText(preview, f"{n}:{d['label']} {d['score']:.2f}", (p1[0], max(12, p1[1] - 4)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.45, color, 1, cv2.LINE_AA)

    out = args.tiling_dir
    if reports:
        with open(os.path.join(out, "reports.csv"), "w", newline="") as f:
            wr = csv.DictWriter(f, fieldnames=list(reports[0].keys()))
            wr.writeheader()
            wr.writerows(reports)
    json.dump({"type": "FeatureCollection", "features": features},
              open(os.path.join(out, "detections.geojson"), "w"), indent=1)
    cv2.imwrite(os.path.join(out, "preview.png"), preview)

    print(f"{len(raw)} raw detections -> {len(dets)} after overlap merge")
    print(f"observed_at={observed_at}  location_uncertainty_m={uncertainty} (ODM ce90={ce90})")
    for n, r in enumerate(reports):
        extra = f"  area={r['area_m2']} m²  road_contact={r['road_contact']}" if r["area_m2"] != "" else ""
        print(f"  [{n}] {r['raw_label']:<12} score={r['extraction_confidence']:.2f}  "
              f"{r['box_w_m']:.1f} x {r['box_h_m']:.1f} m  ({r['lat']:.6f}, {r['lon']:.6f})  tiles={r['tiles_merged']}{extra}")


if __name__ == "__main__":
    main()
