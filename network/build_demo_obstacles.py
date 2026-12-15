"""DEMO: obstacle list for the network step = drone-pipeline obstacles + the simulated network scenario.

Drone obstacles come from the consolidation lifecycle state (data/consolidation_test/state.gpkg) with their
status as of a chosen time (default: after Flight B, when the hero blockage is on the EOC map). Their locations
are simulated placements on Panama City streets (placements.json). The simulated scenario rows come from
simulate_obstacles.py. Every row carries `source` and a short `label` (street + kind) for maps and lists.

Usage:  cv/.venv/Scripts/python.exe network/build_demo_obstacles.py data/network/panama_city \
            data/consolidation_test [--as-of 2026-10-10T21:00]
Writes <net_dir>/obstacles_demo.csv (export schema; feed to snap_obstacles.py).
"""

import argparse
import json
import re

import geopandas as gpd
import pandas as pd

KIND = {"road_blocked": "road blocked", "vehicle_on_road": "vehicle on road"}


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("net_dir")
    ap.add_argument("test_dir")
    ap.add_argument("--as-of", default="2026-10-10T21:00")
    a = ap.parse_args()

    st = f"{a.test_dir}/state.gpkg"
    ev = gpd.read_file(st, layer="events")
    ob = gpd.read_file(st, layer="obstacles").to_crs(4326)
    place = json.load(open(f"{a.test_dir}/placements.json"))
    sc = ev[ev["event"].isin(["created", "status_change"]) & (ev["at"].str[:16] <= a.as_of)]
    status = sc.groupby("obstacle_id")["to_status"].last()
    ob = ob[ob["obstacle_id"].isin(status.index)].copy()
    ob["status"] = ob["obstacle_id"].map(status)

    # which placed site each obstacle belongs to (nearest placement)
    sites = {k: v for k, v in place.items() if "same_as" not in v}
    utm = sites[next(iter(sites))]["epsg"]
    pts = ob.to_crs(utm)
    def site_of(g):
        return min(sites, key=lambda k: (g.x - sites[k]["origin_x"] - 40) ** 2 + (g.y - sites[k]["origin_y"] + 30) ** 2)
    ob["street"] = [sites[site_of(g)]["street"] for g in pts.geometry]
    hero = ob[ob["type"] == "road_blocked"].sort_values("footprint_area_m2").iloc[-1]["obstacle_id"] \
        if (ob["street"] == sites["site1_15121"]["street"]).any() else None
    hero = ob[(ob["street"] == sites["site1_15121"]["street"]) & (ob["type"] == "road_blocked")] \
        .sort_values("footprint_area_m2").iloc[-1]["obstacle_id"]

    drone = pd.DataFrame({
        "obstacle_id": ob["obstacle_id"], "type": ob["type"], "cause": "drone detection",
        "passability": ob["passability"], "status": ob["status"], "confidence": ob["confidence"].round(2),
        "network_cost_factor": ob["network_cost_factor"], "safety_critical": ob["safety_critical"],
        "last_confirmed_at": ob["last_confirmed_at"],
        "description": [f"Drone detection ({KIND.get(t, t)}), simulated placement on {s}" for t, s in zip(ob["type"], ob["street"])],
        "lon": ob.geometry.x.round(7), "lat": ob.geometry.y.round(7), "source": "drone pipeline",
        "label": [f"{s} · {'fallen trees' if o == hero else KIND.get(t, t)} (drone)" for o, s, t in
                  zip(ob["obstacle_id"], ob["street"], ob["type"])],
        "hero": ob["obstacle_id"] == hero})
    sim = pd.read_csv(f"{a.net_dir}/obstacles_simulated.csv")
    sim["source"] = "simulated scenario"
    sim["label"] = [re.sub(r"^SIMULATED (road blocked|vehicle on road) on (.*)$", r"\2 · \1 (simulated)", d) for d in sim["description"]]
    sim["hero"] = False
    out = pd.concat([drone, sim], ignore_index=True)
    out.to_csv(f"{a.net_dir}/obstacles_demo.csv", index=False)
    print(f"{len(drone)} drone + {len(sim)} simulated -> {a.net_dir}/obstacles_demo.csv")
    print(out[["source", "status", "label"]].to_string(index=False))


if __name__ == "__main__":
    main()
