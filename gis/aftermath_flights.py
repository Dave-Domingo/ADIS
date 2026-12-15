"""EXERCISE ONLY: the early-aftermath drone flights for the offline EOC demo, from real photos at SIMULATED places.

The first day after landfall, recon flights photograph the approaches that matter: shelters, hospitals, fire stations,
supply and evacuation routes. This takes held-out RescueNet photos (test and validation splits, never trained on),
places each one so its labelled blocked road lies along a real street of the same direction near such a target
(as pipeline/tests/place_scenes.py), and runs the deployed path on it: synthetic georeference -> tiles -> champion
model on the GPU -> road check -> V-4 batch. Detections are the model's own; only the locations are simulated.

  TWICE    flown on the 08:30 and 12:30 recon flights: a repeat sighting, so consolidation puts it on the EOC map
  ONCE     flown once between 09:00 and 19:30: lands in the review queue (the flood of reports a reviewer works)
  CLEARED  confirmed in the morning, then an engineer team reports the road open (decision "clear" at 17:30)

The 9 obstacles step 6 ranks (network/build_demo_obstacles.py) are untouched; targets keep clear of them and of the
two drone sites, so clip H's Sherman Avenue review still has the site to itself.

Writes data/eoc_demo/aftermath/: placements.json, scenes/<key>/scoring, batches/<key>_<hhmm>/obstacles.gpkg,
flights.json (batch, observed_at, key, plan); and data/eoc_demo/imagery/aftermath/<key>.tif (4 cm, JPEG) for the
reviewer. Scored scenes are cached; delete the folder to redo.
Run from the "SAS Hackathon" folder:  cv/.venv/Scripts/python.exe gis/aftermath_flights.py
"""

import json
import os
import shutil
import subprocess
import sys

import cv2
import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.enums import Resampling
from shapely.geometry import Point

PY = sys.executable
M = "cv/models/keylucent-b2-run1b-ep07"
ROADS = "data/network/panama_city/links.geojson"
OUT = "data/eoc_demo/aftermath"
IMAGERY = "data/eoc_demo/imagery/aftermath"
POOLS = ["data/rescuenet_test", "data/rescuenet_val"]  # held out from training
EXCLUDE = {"15121", "16088", "11358"}  # the two drone sites
STEP6 = "data/network/panama_city/obstacles_demo.csv"
SITES = [(-85.6800, 30.1734), (-85.6329, 30.1799)]  # West 14th Street, Sherman Avenue
CELL, EPSG, ROAD_CLASS = 0.02, 32616, 8
DAY = "2026-10-10T"
TWICE, CLEAR_AT = ["08:30", "12:30"], "17:30"

# (key, what it cuts off, lon, lat, plan, single-pass time)
TARGETS = [
    ("shelter1", "Shelter 1 approach", -85.6683, 30.1688, "twice", None),
    ("shelter2", "Shelter 2 approach", -85.6407, 30.1671, "twice", None),
    ("shelter3", "Shelter 3 approach", -85.6905, 30.1777, "twice", None),
    ("hosp_sh_w", "Sacred Heart hospital, west approach", -85.6525, 30.1598, "twice", None),
    ("hosp_sh_s", "Sacred Heart hospital, south approach", -85.6480, 30.1575, "twice", None),
    ("hosp_north", "North hospitals approach", -85.6650, 30.1850, "twice", None),
    ("msr1_w", "MSR 1 west", -85.6935, 30.1753, "twice", None),
    ("msr2_n", "MSR 2 north", -85.6600, 30.1810, "twice", None),
    ("evac_sr390", "Evacuation route SR 390", -85.6965, 30.1918, "twice", None),
    ("fire_e", "Fire station east approach", -85.6335, 30.1600, "twice", None),
    ("eoc", "EOC approach", -85.6455, 30.1782, "twice", None),
    ("clr_msr1_e", "MSR 1 east", -85.6290, 30.1751, "cleared", None),
    ("clr_msr2_s", "MSR 2 south", -85.6600, 30.1600, "cleared", None),
    ("clr_asr1", "ASR 1", -85.6745, 30.1680, "cleared", None),
    ("r01", "", -85.6950, 30.1700, "once", "09:10"), ("r02", "", -85.6800, 30.1645, "once", "09:40"),
    ("r03", "", -85.6720, 30.1600, "once", "10:20"), ("r04", "", -85.6650, 30.1560, "once", "11:05"),
    ("r05", "", -85.6560, 30.1545, "once", "11:50"), ("r06", "", -85.6420, 30.1545, "once", "13:15"),
    ("r07", "", -85.6300, 30.1530, "once", "13:40"), ("r08", "", -85.6250, 30.1625, "once", "14:20"),
    ("r09", "", -85.6215, 30.1700, "once", "15:00"), ("r10", "", -85.6270, 30.1860, "once", "15:35"),
    ("r11", "", -85.6400, 30.1885, "once", "16:10"), ("r12", "", -85.6520, 30.1860, "once", "16:45"),
    ("r13", "", -85.6750, 30.1915, "once", "17:20"), ("r14", "", -85.6880, 30.1880, "once", "17:55"),
    ("r15", "", -85.6990, 30.1820, "once", "18:30"), ("r16", "", -85.6560, 30.1655, "once", "18:50"),
    ("r17", "", -85.6780, 30.1765, "once", "19:05"), ("r18", "", -85.6620, 30.1625, "once", "19:20"),
    ("r19", "", -85.6480, 30.1700, "once", "19:30"), ("r20", "", -85.6370, 30.1725, "once", "19:35"),
]
SEARCH_M, MIN_SEP_M, SITE_SEP_M, MAX_DIFF = 260, 110, 320, 8


def run(*args):
    r = subprocess.run([PY, *args], capture_output=True, text=True)
    if r.returncode:
        print(r.stdout[-2000:], r.stderr[-3000:])
        sys.exit(1)


def blob_axis(label_png):
    """Centroid (px), bearing (deg, 0 = north, mod 180) and share of the largest labelled blocked-road area."""
    lab = cv2.imread(label_png, cv2.IMREAD_UNCHANGED)
    lab = lab[..., 0] if lab.ndim == 3 else lab
    n, cc, stats, cents = cv2.connectedComponentsWithStats((lab == ROAD_CLASS).astype(np.uint8))
    if n < 2:
        return None
    k = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    if stats[k, cv2.CC_STAT_AREA] < 0.01 * lab.size:
        return None
    ys, xs = np.nonzero(cc == k)
    pts = np.stack([xs - xs.mean(), -(ys - ys.mean())], 1)
    e, nth = np.linalg.eigh(np.cov(pts.T))[1][:, -1]
    return tuple(cents[k]), float(np.degrees(np.arctan2(e, nth)) % 180)


def image_pool():
    rows = []
    for d in POOLS:
        for f in sorted(os.listdir(f"{d}/images")):
            img = f[:-4]
            lab = f"{d}/labels/{img}_lab.png"
            if img in EXCLUDE or not os.path.exists(lab):
                continue
            b = blob_axis(lab)
            if b:
                rows.append({"image_id": img, "pool": d, "cx": b[0][0], "cy": b[0][1], "bearing": b[1]})
    return pd.DataFrame(rows)


def place(segs, pool):
    def to_utm(lon, lat):
        return gpd.GeoSeries([Point(lon, lat)], crs=4326).to_crs(EPSG).iloc[0]
    step6 = pd.read_csv(STEP6)
    avoid = [to_utm(x, y) for x, y in zip(step6.lon, step6.lat)]
    sites = [to_utm(*s) for s in SITES]
    used_imgs, used_pts, out = set(), [], {}
    for key, why, lon, lat, plan, when in TARGETS:
        t = to_utm(lon, lat)
        best = None
        for _, s in segs[segs.geometry.distance(t) < SEARCH_M].iterrows():
            d = s.geometry.project(t, normalized=True)
            p = s.geometry.interpolate(min(max(d, 0.3), 0.7), normalized=True)
            if any(p.distance(a) < MIN_SEP_M for a in used_pts + avoid) or any(p.distance(a) < SITE_SEP_M for a in sites):
                continue
            for _, im in pool[~pool.image_id.isin(used_imgs)].iterrows():
                diff = min(abs(im.bearing - s.bearing), 180 - abs(im.bearing - s.bearing))
                if diff <= MAX_DIFF:
                    score = p.distance(t) + 12 * diff
                    if best is None or score < best[0]:
                        best = (score, s, p, im, diff)
        if best is None:
            print(f"  {key}: no street / photo match near target, skipped")
            continue
        _, s, p, im, diff = best
        used_imgs.add(im.image_id)
        used_pts.append(p)
        out[key] = {"image_id": im.image_id, "pool": im.pool, "epsg": EPSG, "why": why, "plan": plan, "when": when,
                    "origin_x": round(p.x - im.cx * CELL, 2), "origin_y": round(p.y + im.cy * CELL, 2),
                    "street": s["name"] or "unnamed street", "highway": s["highway"],
                    "bearing_deg": round(im.bearing, 1), "street_bearing_deg": round(float(s.bearing), 1)}
        print(f"  {key}: photo {im.image_id} on {out[key]['street']} ({diff:.0f}° off, {p.distance(to_utm(lon, lat)):.0f} m "
              f"from target)")
    return out


def scene(key, p):
    """Real photo at its simulated placement -> tiles -> champion scoring (cached); reviewer imagery copy."""
    d, img = f"{OUT}/scenes/{key}", p["image_id"]
    if not os.path.exists(f"{d}/scoring/classmap.tif"):
        run("cv/tests/make_synthetic_georef.py", f"{p['pool']}/images/{img}.jpg", f"{p['pool']}/labels/{img}_lab.png",
            d, "--origin", str(p["origin_x"]), str(p["origin_y"]), "--epsg", str(p["epsg"]))
        ortho = f"{d}/{img}_synthetic_ortho.tif"
        run("cv/tile_orthophoto.py", ortho, f"{d}/scoring", "--tile", "1024", "--overlap", "256",
            "--raster-id", f"synthetic/aftermath/{key}")
        run("cv/score_tiles_seg.py", f"{d}/scoring", f"{M}/segformer_1024x1024_fp16.onnx", f"{M}/labels.txt", ortho,
            "--device", "cuda")
        with rasterio.open(ortho) as src:  # 4 cm JPEG copy for the reviewer, then drop the 36 MB original
            prof = src.profile | {"width": src.width // 2, "height": src.height // 2, "count": 3, "compress": "jpeg",
                                  "photometric": "ycbcr", "tiled": True, "transform": src.transform * src.transform.scale(2)}
            prof.pop("blockxsize", None), prof.pop("blockysize", None)
            data = src.read([1, 2, 3], out_shape=(3, prof["height"], prof["width"]), resampling=Resampling.average)
        os.makedirs(IMAGERY, exist_ok=True)
        with rasterio.open(f"{IMAGERY}/{key}.tif", "w", **prof) as dst:
            dst.write(data)
        shutil.rmtree(f"{d}/scoring/tiles", ignore_errors=True)
        os.remove(ortho)
    return d


def main():
    os.makedirs(OUT, exist_ok=True)
    segs = gpd.read_file(ROADS).to_crs(EPSG)
    segs = segs[segs.highway.isin({"trunk", "primary", "secondary", "tertiary", "residential", "unclassified"})].copy()
    ends = [(np.asarray(g.coords)[0], np.asarray(g.coords)[-1]) for g in segs.geometry]
    segs["straight"] = [np.hypot(*(b - a)) / g.length if g.length else 0 for (a, b), g in zip(ends, segs.geometry)]
    segs["bearing"] = [float(np.degrees(np.arctan2(*(b - a))) % 180) for a, b in ends]
    segs = segs[(segs.length >= 70) & (segs.straight > 0.97)]

    pj = f"{OUT}/placements.json"
    if os.path.exists(pj):
        placements = json.load(open(pj))
    else:
        print("matching photos to streets...")
        placements = place(segs, image_pool())
        json.dump(placements, open(pj, "w"), indent=2)

    flights = []
    for i, (key, p) in enumerate(placements.items(), 1):
        print(f"[{i}/{len(placements)}] {key}: photo {p['image_id']} on {p['street']}", flush=True)
        d = scene(key, p)
        for hhmm in (TWICE if p["plan"] in ("twice", "cleared") else [p["when"]]):
            src = f"{key}_{hhmm.replace(':', '')}"
            out = f"{OUT}/batches/{src}"
            if not os.path.exists(f"{out}/obstacles.gpkg"):
                run("cv/mask_to_features.py", f"{d}/scoring", M, out, "--source-id", f"aftermath/{src}",
                    "--observed-at", f"{DAY}{hhmm}:00+00:00", "--roads", ROADS)
            flights.append({"batch": f"{out}/obstacles.gpkg", "observed_at": f"{DAY}{hhmm}:00+00:00", "key": key,
                            "plan": p["plan"]})
    json.dump({"clear_at": f"{DAY}{CLEAR_AT}:00+00:00", "flights": flights, "placements": placements},
              open(f"{OUT}/flights.json", "w"), indent=2)
    print(f"{len(placements)} scenes, {len(flights)} batches -> {OUT}/flights.json")


if __name__ == "__main__":
    main()
