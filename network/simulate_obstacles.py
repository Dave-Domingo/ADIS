"""DEMO ONLY: a simulated obstacle scenario on a real road network, in the consolidation export schema.

Real obstacles come from pipeline/consolidate.py (exports/eoc_active.csv). Until we have georeferenced
post-disaster imagery, this places N obstacles on randomly chosen (seeded) road segments of the demo area so
the network step can be exercised end to end. Every row says SIMULATED in `description` and `cause`.

Mix: blocked roads (verified / active), vehicles on road (partial, cost factor 3.0 as in consolidate.py
TYPE_RULES), and one pending_review obstacle that the network step must ignore. Points are offset a few
meters from the road centerline so snapping is exercised.

Usage:  cv/.venv/Scripts/python.exe network/simulate_obstacles.py data/network/panama_city [--n 8] [--seed 7]
"""

import argparse
import datetime as dt
import uuid

import geopandas as gpd
import numpy as np
import pandas as pd

ROAD_CLASSES = {"primary", "secondary", "tertiary", "residential", "unclassified"}
PLAN = [("road_blocked", "blocked", "verified", 1.0), ("road_blocked", "blocked", "active", 1.0),
        ("road_blocked", "blocked", "active", 1.0), ("road_blocked", "blocked", "verified", 1.0),
        ("road_blocked", "blocked", "active", 1.0), ("vehicle_on_road", "partial", "active", 3.0),
        ("vehicle_on_road", "partial", "verified", 3.0), ("road_blocked", "blocked", "pending_review", 1.0)]


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("net_dir")
    ap.add_argument("--n", type=int, default=8)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()
    rng = np.random.default_rng(args.seed)

    segs = gpd.read_file(f"{args.net_dir}/links.geojson")
    segs = segs[segs["highway"].isin(ROAD_CLASSES)].reset_index(drop=True)
    utm = segs.estimate_utm_crs()
    segs_m = segs.to_crs(utm)
    pick = rng.choice(len(segs_m), size=args.n, replace=False)
    now = dt.datetime(2026, 10, 10, 21, 0, tzinfo=dt.timezone.utc)
    rows, pts = [], []
    for i, idx in enumerate(pick):
        typ, pas, status, factor = PLAN[i % len(PLAN)]
        line = segs_m.geometry.iloc[idx]
        mid = line.interpolate(0.5, normalized=True)
        a, b = line.interpolate(0.45, normalized=True), line.interpolate(0.55, normalized=True)
        nx, ny = -(b.y - a.y), b.x - a.x  # unit normal: offset 4 m off the centerline
        norm = np.hypot(nx, ny) or 1.0
        pts.append((mid.x + 4 * nx / norm, mid.y + 4 * ny / norm))
        rows.append({"obstacle_id": str(uuid.UUID(bytes=rng.bytes(16), version=4)),
                     "type": typ, "cause": "SIMULATED", "passability": pas, "status": status,
                     "confidence": round(float(rng.uniform(0.6, 0.99)), 2) if status != "pending_review" else 0.62,
                     "network_cost_factor": factor, "safety_critical": False,
                     "last_confirmed_at": (now - dt.timedelta(minutes=int(rng.integers(0, 600)))).isoformat(),
                     "description": f"SIMULATED {typ.replace('_', ' ')} on {segs_m['name'].iloc[idx] or 'unnamed road'}"})
    g = gpd.GeoDataFrame(rows, geometry=gpd.points_from_xy(*zip(*pts)), crs=utm).to_crs(4326)
    g["lon"], g["lat"] = g.geometry.x.round(7), g.geometry.y.round(7)
    out = f"{args.net_dir}/obstacles_simulated.csv"
    pd.DataFrame(g.drop(columns="geometry")).to_csv(out, index=False)
    print(f"{len(g)} simulated obstacles -> {out}")
    print(g[["type", "passability", "status", "description"]].to_string(index=False))


if __name__ == "__main__":
    main()
