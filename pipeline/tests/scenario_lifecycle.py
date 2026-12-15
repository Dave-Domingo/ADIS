"""Lifecycle scenario test for consolidation (LOGIC TEST with synthetic coordinates and simulated times).

Builds V-4 batches from labelled RescueNet test frames placed at simulated Panama City locations
(placements.json from place_scenes.py; road check against OpenStreetMap streets), then runs four
consolidation passes with --as-of to walk obstacles through: review queue -> repeat sighting (auto-publish)
-> reviewer reject/verify -> negative evidence (cleared) -> TTL expiry.

Run from the "SAS Hackathon" folder:  cv/.venv/Scripts/python.exe pipeline/tests/scenario_lifecycle.py
"""

import csv
import json
import os
import shutil
import subprocess
import sys

import geopandas as gpd

ROOT = os.getcwd()
PY = os.path.join("cv", ".venv", "Scripts", "python.exe")
M = "cv/models/keylucent-b2-run1b-ep07"
T = "data/consolidation_test"
STATE = f"{T}/state.gpkg"
ROADS = "data/network/panama_city/links.geojson"
PLACE = json.load(open(f"{T}/placements.json"))


def run(*args):
    r = subprocess.run([PY, *args], capture_output=True, text=True)
    if r.returncode:
        print(r.stdout[-2000:], r.stderr[-3000:]); sys.exit(1)
    return r.stdout


def scene(name):
    """Synthetic orthophoto at its simulated placement -> tiles -> champion scoring (cached per placement)."""
    p = PLACE[name]
    img_id = p["image_id"]
    d = f"{T}/scenes/{name}"
    if not os.path.exists(f"{d}/scoring/classmap.tif"):
        run("cv/tests/make_synthetic_georef.py", f"data/rescuenet_test/images/{img_id}.jpg",
            f"data/rescuenet_test/labels/{img_id}_lab.png", d, "--origin", str(p["origin_x"]), str(p["origin_y"]),
            "--epsg", str(p["epsg"]))
        run("cv/tile_orthophoto.py", f"{d}/{img_id}_synthetic_ortho.tif", f"{d}/scoring", "--tile", "1024",
            "--overlap", "256", "--raster-id", f"synthetic/{name}")
        run("cv/score_tiles_seg.py", f"{d}/scoring", f"{M}/segformer_1024x1024_fp16.onnx", f"{M}/labels.txt",
            f"{d}/{img_id}_synthetic_ortho.tif", "--device", "cuda")
    return d


def batch(scene_dir, source, observed):
    out = f"{T}/batches/{source}"
    shutil.rmtree(out, ignore_errors=True)
    run("cv/mask_to_features.py", f"{scene_dir}/scoring", M, out, "--source-id", source, "--observed-at", observed,
        "--roads", ROADS)
    return f"{out}/obstacles.gpkg"


def consolidate(as_of, *batches, decisions=None):
    args = ["pipeline/consolidate.py", "--state", STATE, "--as-of", as_of]
    for b in batches:
        args += ["--batch", b]
    if decisions:
        args += ["--decisions", decisions]
    run(*args)
    o = gpd.read_file(STATE, layer="obstacles").sort_values(["type", "footprint_area_m2"])
    print(f"\n=== as of {as_of}")
    for r in o.itertuples():
        print(f"  {r.obstacle_id[:8]} {r.type:<16} area {r.footprint_area_m2:7.1f} m2  conf {r.confidence:.2f}  "
              f"passes {r.pass_count}  {r.status:<15} <- {r.status_reason}")
    return o


def main():
    shutil.rmtree(f"{T}/batches", ignore_errors=True)
    if os.path.exists(STATE):
        os.remove(STATE)
    s15121 = scene("site1_15121")     # hero: fallen trees across a road
    s11358 = scene("site2_11358")     # heavy blockage + vehicles
    s16088 = scene("site1_16088")     # same place as site 1, later flight: a clean frame (stand-in, debris removed)

    a1 = batch(s15121, "flightA_site1", "2026-10-10T14:00:00+00:00")
    a2 = batch(s11358, "flightA_site2", "2026-10-10T14:00:00+00:00")
    o = consolidate("2026-10-10T15:00:00+00:00", a1, a2)

    # reviewer at site 2 (selected by location: within 200 m of its placement): verify the blocked road,
    # reject the vehicle (e.g. "parked, not obstructing")
    p2 = PLACE["site2_11358"]
    oo = o.to_crs(epsg=p2["epsg"])
    near2 = oo.geometry.distance(gpd.points_from_xy([p2["origin_x"] + 40], [p2["origin_y"] - 30])[0]) < 200
    site2 = o[near2.values & (o["status"] == "pending_review")]
    rbs, vehs = site2[site2["type"] == "road_blocked"], site2[site2["type"] == "vehicle_on_road"]
    rb = rbs.sort_values("footprint_area_m2").iloc[-1]
    veh = vehs.iloc[0] if len(vehs) else None
    dec = f"{T}/decisions_run2.csv"
    with open(dec, "w", newline="") as f:
        w = csv.writer(f); w.writerow(["obstacle_id", "decision", "reviewer", "decided_at", "note"])
        w.writerow([rb.obstacle_id, "verify", "reviewer_1", "2026-10-10T19:00:00+00:00", "confirmed on imagery"])
        if veh is not None:
            w.writerow([veh.obstacle_id, "reject", "reviewer_1", "2026-10-10T19:05:00+00:00", "parked, not obstructing"])
    b = batch(s15121, "flightB_site1", "2026-10-10T20:00:00+00:00")
    consolidate("2026-10-10T21:00:00+00:00", b, decisions=dec)

    c = batch(s16088, "flightC_site1", "2026-10-11T20:00:00+00:00")
    consolidate("2026-10-11T21:00:00+00:00", c)
    consolidate("2026-10-14T15:00:00+00:00")

    ev = gpd.read_file(STATE, layer="events")
    print(f"\naudit trail: {len(ev)} events; by kind: {ev['event'].value_counts().to_dict()}")
    print("exports:", sorted(os.listdir(f"{T}/exports")))


if __name__ == "__main__":
    main()
