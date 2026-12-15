"""Step 6 offline: obstacle priority + clearing order on the field laptop (networkx), the counterpart of
network_impact.sas (SAS Viya optNetwork). Same inputs, measure and method:

  measure    response time from the nearest facility (hospital, fire/EMS station) to every intersection; an
             unreachable intersection costs PENALTY min
  scenarios  blocked segment = removed (both directions); partial = travel time x factor
  isolated   each obstacle on its own vs no obstacles
  clearing   greedy: each round clears the obstacle whose removal lowers total cost most

Also maps the SAS run's ranking (net_results_sas.csv) onto the obstacles now on the EOC map, so the GIS can show
either. Both are written into the ADIS package as point layers next to eoc_active, with what an EOC needs to judge
each one: the street, the routes it sits on, the facilities within reach, what was detected (type, confidence, size,
sources, a photo crop from export_package.py --imagery), and its effect on response: how many intersections get
slower and by how much at worst.

Usage (from the "SAS Hackathon" folder):
  cv/.venv/Scripts/python.exe network/offline_priority.py --check
        rank the 9 obstacles the SAS run ranked and compare with its results
  cv/.venv/Scripts/python.exe network/offline_priority.py --package data/eoc_demo/package/adis_package.gpkg
        rank every obstacle on the EOC map -> layers priority_offline, priority_sas (+ priority_offline.csv)
"""

import argparse
import math
import os

import geopandas as gpd
import networkx as nx
import pandas as pd

NET = "data/network/panama_city"
SAS_RESULTS = f"{NET}/net_results_sas.csv"
PENALTY = 30.0
MAX_SNAP_M = 25.0
MATCH_M = 25.0  # SAS row -> obstacle on the map
COP = "data/eoc_demo/cop/cop_scenario.gpkg"
THUMBS = "data/eoc_demo/package/thumbs"  # set from the package path
ROUTE_M, FACILITY_M = 15.0, 200.0  # obstacle on a route / near a facility (as the QGIS project)
CRITICAL = {"Shelter", "EOC", "Alternate care site", "Staging area", "Helispot", "POD"}


def load_network(net_dir):
    links = pd.read_csv(f"{net_dir}/links.csv")
    nodes = pd.read_csv(f"{net_dir}/nodes.csv")["node_id"].tolist()
    g = nx.DiGraph()
    g.add_nodes_from(nodes)
    for r in links.itertuples():
        g.add_edge(r.from_node, r.to_node, w=r.travel_min, seg_id=r.seg_id)
    sources = pd.read_csv(f"{net_dir}/facilities.csv")["node_id"].unique().tolist()
    return g, sources, len(nodes)


def solve(g, sources, nnodes, blocked):
    """Total cost with obstacles {seg_id: factor} (0 = closed): sum of response minutes + PENALTY per cut node."""
    def weight(u, v, d):
        f = blocked.get(d["seg_id"], 1.0)
        return None if f == 0 else d["w"] * f  # None hides the edge
    dist = nx.multi_source_dijkstra_path_length(g, sources, weight=weight)
    cut = nnodes - len(dist)
    total = sum(dist.values())
    return {"cost": total + PENALTY * cut, "cut": cut, "mean": total / max(len(dist), 1), "dist": dist}


def scenario(obs, idx):
    """Two obstacles on one segment: closed wins, else the larger slow-down."""
    out = {}
    for i in idx:
        seg, f = obs.at[i, "road_segment_id"], float(obs.at[i, "network_factor"])
        out[seg] = 0.0 if f == 0 or out.get(seg) == 0 else max(f, out.get(seg, 0.0))
    return out


def rank(obs, net_dir=NET):
    """obs: rows with road_segment_id, network_factor. Adds isolated impact, clearing rank / benefit, summary."""
    g, sources, nnodes = load_network(net_dir)
    obs = obs.reset_index(drop=True).copy()
    allidx = list(obs.index)
    base = solve(g, sources, nnodes, {})
    allr = solve(g, sources, nnodes, scenario(obs, allidx))
    iso, isocut, slower, worst = {}, {}, {}, {}
    for i in allidx:
        o = solve(g, sources, nnodes, scenario(obs, [i]))
        iso[i], isocut[i] = round(o["cost"] - base["cost"], 2), o["cut"] - base["cut"]
        delays = [o["dist"].get(n, math.inf) - d for n, d in base["dist"].items()]
        slower[i] = sum(x > 0.005 for x in delays)  # intersections whose nearest-responder time rises
        worst[i] = round(max([x for x in delays if math.isfinite(x)] + [0.0]), 2)
    remaining, ranks, benefit, prev = list(allidx), {}, {}, allr["cost"]
    curve = [{"step": 0, "cleared": "", "mean_response_min": allr["mean"], "cut_off": allr["cut"]}]
    k = 0
    while remaining:
        k += 1
        best, bestres = None, None
        for j in remaining:  # first strictly best wins, as in the SAS loop
            o = solve(g, sources, nnodes, scenario(obs, [m for m in remaining if m != j]))
            if best is None or o["cost"] < bestres["cost"]:
                best, bestres = j, o
        ranks[best], benefit[best], prev = k, round(prev - bestres["cost"], 2), bestres["cost"]
        curve.append({"step": k, "cleared": obs.at[best, "obstacle_id"], "mean_response_min": bestres["mean"],
                      "cut_off": bestres["cut"]})
        remaining.remove(best)
    maxiso = max(iso.values()) if iso else 0
    obs["isolated_added_min"] = obs.index.map(iso)
    obs["isolated_cut_off"] = obs.index.map(isocut)
    obs["intersections_slower"] = obs.index.map(slower)
    obs["worst_delay_min"] = obs.index.map(worst)
    obs["priority_score"] = [round(100 * iso[i] / maxiso, 1) if maxiso > 0 else 0.0 for i in obs.index]
    obs["clearing_rank"] = obs.index.map(ranks)
    obs["clearing_benefit_min"] = obs.index.map(benefit)
    obs["impact_summary"] = [f"Clear #{ranks[i]}: clearing it then saves {benefit[i]:.1f} intersection-min of response "
                             f"time; on its own it adds {iso[i]:.1f} and cuts off {isocut[i]} intersections"
                             for i in obs.index]
    return obs, pd.DataFrame(curve), base


def snap(pts, net_dir=NET):
    """Obstacle points (GeoDataFrame) -> road_segment_id, snap distance, network factor (as snap_obstacles.py)."""
    segs = gpd.read_file(f"{net_dir}/links.geojson")
    utm = segs.estimate_utm_crs()
    p = pts.to_crs(utm)
    j = gpd.sjoin_nearest(p, segs.to_crs(utm)[["seg_id", "geometry"]], how="left", distance_col="snap_distance_m")
    j = j[~j.index.duplicated()]
    out = pts.copy()
    out["road_segment_id"], out["snap_distance_m"] = j["seg_id"].values, j["snap_distance_m"].round(1).values
    out["network_factor"] = [0.0 if pas == "blocked" else float(f) if pd.notna(f) and f else 1.0
                             for pas, f in zip(out["passability"], out["network_cost_factor"])]
    return out[out["snap_distance_m"] <= MAX_SNAP_M]


def context(active, net_dir=NET, cop=COP):
    """Per obstacle on the map: street, routes it sits on, critical facilities within FACILITY_M, detection facts."""
    segs = gpd.read_file(f"{net_dir}/links.geojson")
    utm = segs.estimate_utm_crs()
    pts = active.to_crs(utm)
    j = gpd.sjoin_nearest(pts[["obstacle_id", "geometry"]], segs.to_crs(utm)[["name", "geometry"]], how="left")
    street = j[~j.index.duplicated()]["name"].fillna("").replace("", "unnamed street")
    fac = pd.read_csv(f"{net_dir}/facilities.csv")
    fac = gpd.GeoDataFrame({"name": [n if isinstance(n, str) and n else k.replace("_", " ").capitalize()
                                     for n, k in zip(fac["name"], fac["kind"])]},
                           geometry=gpd.points_from_xy(fac.lon, fac.lat), crs=4326).to_crs(utm)
    routes = None
    if os.path.exists(cop):
        inc = gpd.read_file(cop, layer="incident_facilities").to_crs(utm)
        fac = pd.concat([fac, inc[inc["kind"].isin(CRITICAL)][["name", "geometry"]]], ignore_index=True)
        routes = gpd.read_file(cop, layer="routes").to_crs(utm)
    out = pd.DataFrame({"obstacle_id": active["obstacle_id"].values, "street": street.values})
    out["routes"] = ["" if routes is None else ", ".join(sorted(set(routes.loc[routes.distance(p) <= ROUTE_M,
                                                                                "route_id"]))) for p in pts.geometry]
    out["near_facilities"] = [", ".join(sorted(set(fac.loc[fac.distance(p) <= FACILITY_M, "name"])))
                              for p in pts.geometry]
    src = {"vision": "drone (model)", "simulated": "SIMULATED report"}
    out["detected"] = [f"{t} · {src.get(c, c)} · confidence {cf:.2f}" + (f" · {a:.0f} m²" if c == "vision" else "")
                       for t, c, cf, a in zip(active["type_label"], active["source_channels"], active["confidence"],
                                              active["footprint_area_m2"])]
    out["reports"] = active["report_count"].values
    out["last_seen"] = pd.to_datetime(active["last_confirmed_at"]).dt.strftime("%a %H:%M").values
    out["photo"] = [f"thumbs/{i}.jpg" if os.path.exists(os.path.join(THUMBS, f"{i}.jpg")) else ""
                    for i in active["obstacle_id"]]
    return out


def stakes(active, queue, net_dir=NET):
    """What each review-queue item would add if a reviewer confirms it, on top of what the map already has: response
    minutes (all intersections added up) and intersections that get slower. The reviewer works the queue in this order."""
    g, sources, nnodes = load_network(net_dir)
    on_map = scenario(active, list(active.index)) if len(active) else {}
    now = solve(g, sources, nnodes, on_map)
    added, slower, cut = {}, {}, {}
    for i in queue.index:
        o = solve(g, sources, nnodes, {**on_map, **scenario(queue, [i])})
        added[i], cut[i] = round(o["cost"] - now["cost"], 2), o["cut"] - now["cut"]
        slower[i] = sum(o["dist"].get(n, math.inf) - d > 0.005 for n, d in now["dist"].items())
    return queue.index.map(added), queue.index.map(slower), queue.index.map(cut)


def review_context(gpkg, active):
    """Layer review_context: the review queue with the same facts as the priority cards, plus what confirming each
    one would cost the response (stakes); read by the ADIS review panel in QGIS."""
    queue = gpd.read_file(gpkg, layer="review_queue")
    keep = ["obstacle_id", "type_label", "source_channels", "passability", "network_cost_factor", "geometry"]
    cols = ["obstacle_id", "type", "type_label", "confidence", "if_confirmed_min", "if_confirmed_slower", "if_confirmed_cut",
            "street",
            "routes", "near_facilities", "detected", "reports", "last_seen", "photo", "geometry"]
    if not len(queue):
        gpd.GeoDataFrame(columns=cols, geometry="geometry", crs=queue.crs).to_file(gpkg, layer="review_context")
        return
    ctx = context(queue)
    q = snap(queue[keep]).reset_index(drop=True)
    a = snap(active[keep]).reset_index(drop=True) if len(active) else q.iloc[:0]
    q["if_confirmed_min"], q["if_confirmed_slower"], q["if_confirmed_cut"] = stakes(a, q)
    out = queue[["obstacle_id", "type", "type_label", "confidence", "geometry"]].merge(
        q[["obstacle_id", "if_confirmed_min", "if_confirmed_slower", "if_confirmed_cut"]], on="obstacle_id",
        how="left").merge(ctx, on="obstacle_id", how="left")
    stake = ["if_confirmed_min", "if_confirmed_slower", "if_confirmed_cut"]
    out[stake] = out[stake].fillna(0)  # too far from the street network to weigh
    gpd.GeoDataFrame(out, geometry="geometry", crs=queue.crs)[cols].to_file(gpkg, layer="review_context", driver="GPKG")


def check():
    sas = pd.read_csv(SAS_RESULTS)
    sas = sas[sas["network_included"].astype(str) == "True"]
    obs, curve, base = rank(sas[["obstacle_id", "road_segment_id", "network_factor", "label"]])
    m = obs.merge(sas[["obstacle_id", "clearing_rank", "clearing_benefit_min"]], on="obstacle_id",
                  suffixes=("_offline", "_sas"))
    print(m[["label", "clearing_rank_sas", "clearing_rank_offline", "clearing_benefit_min_sas",
             "clearing_benefit_min_offline"]].sort_values("clearing_rank_sas").to_string(index=False))
    same = (m["clearing_rank_sas"] == m["clearing_rank_offline"]).all()
    print("offline order matches SAS:", same)
    return same


def package(gpkg):
    global THUMBS
    THUMBS = os.path.join(os.path.dirname(gpkg), "thumbs")
    active = gpd.read_file(gpkg, layer="eoc_active")
    keep = ["obstacle_id", "type_label", "source_channels", "passability", "network_cost_factor", "geometry"]
    ctx = context(active) if len(active) else pd.DataFrame(columns=["obstacle_id"])
    info = list(ctx.columns[1:])
    cols = ["obstacle_id", "type_label", "source_channels", "clearing_rank", "clearing_benefit_min",
            "isolated_added_min", "isolated_cut_off", "intersections_slower", "worst_delay_min", "priority_score",
            "impact_summary", "rank_label", *info, "geometry"]
    if len(active):
        obs, curve, _ = rank(snap(active[keep]))
        obs["rank_label"] = "#" + obs["clearing_rank"].astype(int).astype(str)
        obs = obs.merge(ctx, on="obstacle_id", how="left")
        offline = gpd.GeoDataFrame(obs, geometry="geometry", crs=active.crs)[cols]
    else:
        offline = gpd.GeoDataFrame(columns=cols, geometry="geometry", crs=active.crs)
    offline["solver"] = "offline (networkx, field laptop)"
    offline.to_file(gpkg, layer="priority_offline", driver="GPKG")  # replaced in place
    pd.DataFrame(offline.drop(columns="geometry")).sort_values("clearing_rank").to_csv(
        os.path.join(os.path.dirname(gpkg), "priority_offline.csv"), index=False, encoding="utf-8-sig")

    # the SAS run's ranking, on whichever of its obstacles are on the EOC map now (ids differ: match by place)
    sas = pd.read_csv(SAS_RESULTS)
    sas = sas[sas["clearing_rank"].notna()]
    sas = gpd.GeoDataFrame(sas, geometry=gpd.points_from_xy(sas.lon, sas.lat), crs=4326)
    utm = sas.estimate_utm_crs()
    j = gpd.sjoin_nearest(active[keep[:3] + ["geometry"]].to_crs(utm),
                          sas[["clearing_rank", "clearing_benefit_min", "isolated_added_min", "isolated_cut_off",
                               "priority_score", "impact_summary", "geometry"]].to_crs(utm),
                          how="inner", max_distance=MATCH_M, distance_col="match_m")
    j = j.sort_values("match_m").drop_duplicates("index_right").drop_duplicates("obstacle_id")
    j["rank_label"] = "#" + j["clearing_rank"].astype(int).astype(str)
    j["solver"] = "SAS Viya network optimization (optNetwork)"
    j = j.merge(ctx, on="obstacle_id", how="left")  # the SAS run reports cost only: delay detail from the offline solve
    j = j.merge(offline[["obstacle_id", "intersections_slower", "worst_delay_min"]], on="obstacle_id", how="left")
    gpd.GeoDataFrame(j, geometry="geometry", crs=utm).to_crs(active.crs)[cols + ["solver"]].to_file(
        gpkg, layer="priority_sas", driver="GPKG")
    review_context(gpkg, active)
    print(f"priority: offline ranked {len(offline)}, SAS ranking on {len(j)} of them, review queue weighed -> {gpkg}")
    open(os.path.join(os.path.dirname(gpkg), "updated.txt"), "w").write(pd.Timestamp.now().isoformat())  # GIS reload


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--package")
    a = ap.parse_args()
    if a.check:
        check()
    if a.package:
        package(a.package)


if __name__ == "__main__":
    main()
