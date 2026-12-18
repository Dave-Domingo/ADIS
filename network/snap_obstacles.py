"""Snap obstacle points to the nearest road segment (§2.2, P8: snapping is a network-step output).

Input: an obstacles CSV in the consolidation export schema (obstacle_id, passability, status,
network_cost_factor, lon, lat, ...), e.g. pipeline exports/eoc_active.csv or the simulated scenario.
Output: <net_dir>/obstacles_snapped.csv = input + road_segment_id, snap_distance_m, network_included,
network_factor. Included = status in {active, verified} and snapped within --max-snap meters.
network_factor: 0 = segment closed (blocked), >1 = travel time multiplied (partial), per §2.2.

Usage:  cv/.venv/Scripts/python.exe network/snap_obstacles.py data/network/panama_city <obstacles.csv> [--max-snap 25]
"""

import argparse

import geopandas as gpd
import pandas as pd

INCLUDED = {"active", "verified"}


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("net_dir")
    ap.add_argument("obstacles_csv")
    ap.add_argument("--max-snap", type=float, default=25.0, help="Meters; farther obstacles are not on this network")
    args = ap.parse_args()

    segs = gpd.read_file(f"{args.net_dir}/links.geojson")
    utm = segs.estimate_utm_crs()
    segs = segs.to_crs(utm)
    obs = pd.read_csv(args.obstacles_csv)
    pts = gpd.GeoDataFrame(obs, geometry=gpd.points_from_xy(obs["lon"], obs["lat"]), crs=4326).to_crs(utm)
    j = gpd.sjoin_nearest(pts, segs[["seg_id", "geometry"]], how="left", distance_col="snap_distance_m")
    j = j[~j.index.duplicated()]  # ties: keep one segment
    obs["road_segment_id"] = j["seg_id"].values
    obs["snap_distance_m"] = j["snap_distance_m"].round(1).values
    on_net = obs["snap_distance_m"] <= args.max_snap
    obs["network_included"] = obs["status"].isin(INCLUDED) & on_net
    obs["network_factor"] = obs.apply(lambda r: 0.0 if r["passability"] == "blocked"
                                      else float(r.get("network_cost_factor") or 1.0), axis=1)
    out = f"{args.net_dir}/obstacles_snapped.csv"
    obs.to_csv(out, index=False)
    print(f"{int(obs['network_included'].sum())}/{len(obs)} obstacles included -> {out}")
    print(obs[["obstacle_id", "status", "passability", "road_segment_id", "snap_distance_m",
               "network_included", "network_factor"]].to_string(index=False))


if __name__ == "__main__":
    main()
