"""Network impact inputs (§2.2): OSM drive network + critical facilities for a demo area -> solver-agnostic CSVs.

Writes to <out_dir>:
  nodes.csv       node_id, lon, lat                       (demand points = road intersections, weight 1)
  links.csv       link_id, from_node, to_node, seg_id, length_m, travel_min, highway, name
                  (directed; a two-way road is two links sharing one seg_id)
  links.geojson   one line per seg_id, for snapping obstacles and for maps
  facilities.csv  facility_id, kind, name, node_id, lon, lat, snap_m  (hospitals, fire / EMS stations)
  area.json       centre, radius, OSM endpoint, retrieval time

Travel time uses osmnx speed imputation (posted maxspeed, else the mean for the road class).
SAS optNetwork and networkx read these files. Other solvers such as ArcGIS Network Analyst should read them (untested).

Usage (from the repo root):
  cv/.venv/Scripts/python.exe network/build_network.py data/network/panama_city --lat 30.1600 --lon -85.6600 --dist 2500
"""

import argparse
import datetime as dt
import json
import os

import geopandas as gpd
import numpy as np
import osmnx as ox
import pandas as pd

ENDPOINTS = ["https://overpass-api.de/api", "https://overpass.private.coffee/api",
             "https://maps.mail.ru/osm/tools/overpass/api", "https://overpass.kumi.systems/api"]
FACILITY_TAGS = {"amenity": ["hospital", "fire_station"], "emergency": ["ambulance_station"]}


def with_fallback(fn):
    last = None
    for url in ENDPOINTS:
        ox.settings.overpass_url = url
        try:
            return fn(), url
        except Exception as e:  # busy public endpoints: try the next mirror
            print(f"  {url} failed: {str(e)[:100]}")
            last = e
    raise SystemExit(f"All Overpass endpoints failed: {last}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("out_dir")
    ap.add_argument("--lat", type=float, required=True)
    ap.add_argument("--lon", type=float, required=True)
    ap.add_argument("--dist", type=int, default=2500, help="Radius in meters")
    args = ap.parse_args()
    ox.settings.cache_folder = "cache/osm_cache"
    ox.settings.requests_timeout = 90
    centre = (args.lat, args.lon)

    G, url = with_fallback(lambda: ox.graph_from_point(centre, dist=args.dist, network_type="drive"))
    G = ox.add_edge_speeds(G)
    G = ox.add_edge_travel_times(G)
    G = ox.truncate.largest_component(G, strongly=True)  # drop fragments no vehicle can leave
    nodes, edges = ox.graph_to_gdfs(G)
    print(f"network: {len(nodes)} nodes, {len(edges)} directed links (largest strongly connected component)")

    os.makedirs(args.out_dir, exist_ok=True)
    nodes = nodes.reset_index()
    pd.DataFrame({"node_id": "N" + nodes["osmid"].astype(str), "lon": nodes["x"].round(7),
                  "lat": nodes["y"].round(7)}).to_csv(f"{args.out_dir}/nodes.csv", index=False)

    edges = edges.reset_index()
    seg = edges.apply(lambda r: f"S{min(r['u'], r['v'])}_{max(r['u'], r['v'])}", axis=1)
    first = lambda v: v[0] if isinstance(v, list) else v
    links = pd.DataFrame({
        "link_id": [f"L{i}" for i in range(len(edges))], "from_node": "N" + edges["u"].astype(str),
        "to_node": "N" + edges["v"].astype(str), "seg_id": seg, "length_m": edges["length"].round(1),
        "travel_min": (edges["travel_time"] / 60).round(4), "highway": edges["highway"].map(first),
        "name": edges["name"].map(first).fillna("")})
    links.to_csv(f"{args.out_dir}/links.csv", index=False)
    segs = gpd.GeoDataFrame(links[["seg_id", "highway", "name"]], geometry=edges.geometry.values, crs=edges.crs)
    segs.drop_duplicates("seg_id").to_file(f"{args.out_dir}/links.geojson", driver="GeoJSON")

    fac, _ = with_fallback(lambda: ox.features_from_point(centre, FACILITY_TAGS, dist=args.dist))
    fac = fac.reset_index()
    pts = fac.to_crs(3857).geometry.centroid.to_crs(4326)
    kind = fac.get("amenity", pd.Series(index=fac.index, dtype=object)).fillna(fac.get("emergency"))
    # nearest network node in a local metric CRS (plain numpy: a few hundred nodes x a few facilities)
    utm = nodes.set_geometry("geometry").estimate_utm_crs()
    nxy = nodes.set_geometry("geometry").to_crs(utm).geometry
    fxy = gpd.GeoSeries(pts, crs=4326).to_crs(utm)
    dist = np.hypot(fxy.x.values[:, None] - nxy.x.values[None, :], fxy.y.values[:, None] - nxy.y.values[None, :])
    nn, d = nodes["osmid"].values[dist.argmin(axis=1)], dist.min(axis=1)
    facilities = pd.DataFrame({"facility_id": [f"F{i + 1}" for i in range(len(fac))], "kind": kind.values,
                               "name": fac.get("name", pd.Series([""] * len(fac))).fillna("").values,
                               "node_id": ["N" + str(n) for n in nn], "lon": pts.x.round(7).values,
                               "lat": pts.y.round(7).values, "snap_m": pd.Series(d).round(1).values})
    facilities = facilities[facilities["snap_m"] <= 300]  # facility must be reachable from the drive network
    facilities.to_csv(f"{args.out_dir}/facilities.csv", index=False)
    print(f"facilities: {len(facilities)}\n{facilities[['facility_id', 'kind', 'name', 'snap_m']].to_string(index=False)}")

    json.dump({"centre_lat": args.lat, "centre_lon": args.lon, "radius_m": args.dist, "overpass": url,
               "retrieved_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
               "attribution": "© OpenStreetMap contributors (ODbL)"}, open(f"{args.out_dir}/area.json", "w"), indent=2)


if __name__ == "__main__":
    main()
