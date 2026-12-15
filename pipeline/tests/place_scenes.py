"""Place lifecycle-test scenes on Panama City streets (SIMULATED locations, demo area D24).

RescueNet frames have no GPS (stripped from the dataset), so each scene is given a simulated position: the
image is placed north-up at 2 cm/px (its metadata scale, P22) so that its labelled blocked road sits on an
OpenStreetMap street with the same direction. The road filter (OSM centrelines) then runs as in deployment.

Writes <out_json>: {scene: {image_id, epsg, origin_x, origin_y, street, highway, bearing_deg}}.
A scene listed with "same_as" reuses another scene's placement (same place, later flight).

Usage (from the "SAS Hackathon" folder):
  cv/.venv/Scripts/python.exe pipeline/tests/place_scenes.py data/network/panama_city/links.geojson \
      data/consolidation_test/placements.json
"""

import argparse
import json

import cv2
import geopandas as gpd
import numpy as np

CELL = 0.02          # m per pixel (RescueNet metadata: 1.99 cm)
EPSG = 32616         # WGS 84 / UTM 16N (Panama City, FL)
ROAD_CLASS = 8       # Road-Blocked
SCENES = [("site1_15121", "15121", None), ("site1_16088", "16088", "site1_15121"), ("site2_11358", "11358", None)]
STREET_TYPES = {"residential", "tertiary", "secondary", "unclassified"}
MIN_SEP_M = 150.0    # keep sites apart


def blob_axis(label_png):
    """Centroid (px) and bearing (deg, 0 = north, clockwise, mod 180) of the largest labelled blocked-road area."""
    lab = cv2.imread(label_png, cv2.IMREAD_UNCHANGED)
    lab = lab[..., 0] if lab.ndim == 3 else lab
    n, cc, stats, cents = cv2.connectedComponentsWithStats((lab == ROAD_CLASS).astype(np.uint8))
    k = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    ys, xs = np.nonzero(cc == k)
    pts = np.stack([xs - xs.mean(), -(ys - ys.mean())], 1)  # east, north
    ev, evec = np.linalg.eigh(np.cov(pts.T))
    e, nth = evec[:, -1]
    return cents[k], float(np.degrees(np.arctan2(e, nth)) % 180), lab.shape


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("roads")
    ap.add_argument("out_json")
    ap.add_argument("--images", default="data/rescuenet_test")
    a = ap.parse_args()
    segs = gpd.read_file(a.roads).to_crs(EPSG)
    segs = segs[segs["highway"].isin(STREET_TYPES)].copy()
    segs["len"] = segs.length
    def endpoints(g):
        c = np.asarray(g.coords); return c[0], c[-1]
    ends = segs.geometry.map(endpoints)
    segs["straight"] = [np.hypot(*(b - a_)) / l if l else 0 for (a_, b), l in zip(ends, segs["len"])]
    segs["bearing"] = [float(np.degrees(np.arctan2(*(b - a_))) % 180) for a_, b in ends]
    segs["mid"] = [g.interpolate(0.5, normalized=True) for g in segs.geometry]
    centre = segs.union_all().centroid
    segs = segs[(segs["len"] >= 70) & (segs["straight"] > 0.97)]

    out, used = {}, []
    for scene, img, same in SCENES:
        if same:
            out[scene] = dict(out[same], image_id=img, same_as=same)
            continue
        (cx, cy), bearing, shape = blob_axis(f"{a.images}/labels/{img}_lab.png")
        cand = segs.copy()
        cand["diff"] = [min(abs(b - bearing), 180 - abs(b - bearing)) for b in cand["bearing"]]
        cand["dc"] = [m.distance(centre) for m in cand["mid"]]
        for p in used:
            cand = cand[[m.distance(p) >= MIN_SEP_M for m in cand["mid"]]]
        best = cand.sort_values(["diff", "dc"]).iloc[0]
        m = best["mid"]
        used.append(m)
        out[scene] = {"image_id": img, "epsg": EPSG, "origin_x": round(m.x - cx * CELL, 2),
                      "origin_y": round(m.y + cy * CELL, 2), "street": best.get("name") or "unnamed street",
                      "highway": best["highway"], "bearing_deg": round(bearing, 1),
                      "street_bearing_deg": round(float(best["bearing"]), 1)}
        print(f"{scene}: road bearing {bearing:.0f}°, placed on {out[scene]['street']} ({best['highway']}, "
              f"{best['bearing']:.0f}°), origin {out[scene]['origin_x']}, {out[scene]['origin_y']}")
    json.dump(out, open(a.out_json, "w"), indent=2)


if __name__ == "__main__":
    main()
