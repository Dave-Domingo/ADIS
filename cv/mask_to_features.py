"""V-4: georeferenced segmentation mask -> obstacle report features (docs/stage_contracts.md §4.3, P17).

Input: the stitched, georeferenced class map (classmap.tif) and confidence map (confidence.tif) written by
score_tiles_seg.py, plus the model folder (for provenance) and optionally the ODM dataset (capture time, GPS error).

Steps
  1. Blobs: connected components of each obstacle class on the full georeferenced raster (no tile seams).
  2. Vectorize: each blob -> footprint polygon (rasterio.features.shapes, simplified) + an interior point.
  3. Attribute: report-record fields (§2.1 related table "reports") + diagnostics.
  4. Road filter (P11): keep features within --road-tol-m of a drivable road centerline. Centerlines come
     from --roads <file> (any OGR format) or --osm (download OpenStreetMap drivable roads for the raster's
     extent via osmnx; cached). Without either, falls back to the model's own road mask (ring contact),
     which can't tell parking lots from roads, and records which method was used.
  5. Write: GeoPackage system of record (layers report_points, report_footprints, filtered_out, coverage) in WGS84, plus
     exports: shapefiles (field names <= 10 chars, see field_aliases.csv), CSV (lat/lon), GeoJSON.

Usage:
  python mask_to_features.py <scoring_dir> <model_dir> <out_dir> [--odm-dir DIR] [--osm | --roads FILE]
"""

import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import uuid

import cv2
import geopandas as gpd
import numpy as np
import rasterio
from rasterio import features
from rasterio.transform import Affine
from shapely.geometry import shape
from shapely.ops import unary_union

# obstacle class -> vocabulary type (§2.3), default passability, minimum footprint
CLASS_RULES = {
    "Road-Blocked": {"type": "road_blocked", "passability": "blocked", "min_m2": 4.0},
    "Vehicle": {"type": "vehicle_on_road", "passability": "partial", "min_m2": 2.0},
}
ROAD_CLASSES = ("Road-Clear", "Road-Blocked")
# OpenStreetMap highway values that vehicles drive on (footways, paths, cycleways, steps excluded)
DRIVABLE = {"motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential",
            "motorway_link", "trunk_link", "primary_link", "secondary_link", "tertiary_link",
            "living_street", "service", "road"}
GPS_FLOOR_M = 3.0  # consumer GNSS absolute accuracy without GCPs (ODM ce90 measures internal fit only)

# report-record field -> shapefile field (<= 10 characters)
SHP_ALIASES = {
    "report_id": "rep_id", "obstacle_id": "obst_id", "channel": "channel", "source_id": "source_id",
    "received_at": "recv_at", "observed_at": "obs_at", "type_guess": "type", "cause_guess": "cause",
    "passability_guess": "passable", "location_uncertainty_m": "loc_unc_m", "extraction_confidence": "conf",
    "evidence_ref": "evid_ref", "model_or_parser_version": "model_ver", "class_label": "cls_label",
    "footprint_area_m2": "area_m2", "on_road": "on_road", "road_filter": "road_flt", "road_dist_m": "road_d_m",
    "map_x": "map_x", "map_y": "map_y", "map_crs": "map_crs", "lon": "lon", "lat": "lat",
}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def odm_metadata(odm_dir):
    observed_at, ce90 = None, None
    if odm_dir:
        shots = os.path.join(odm_dir, "odm_report", "shots.geojson")
        stats = os.path.join(odm_dir, "odm_report", "stats.json")
        if os.path.exists(shots):
            t = [f["properties"]["capture_time"] for f in json.load(open(shots))["features"]]
            observed_at = dt.datetime.fromtimestamp(min(t), dt.timezone.utc).isoformat(timespec="seconds")
        if os.path.exists(stats):
            ce90 = json.load(open(stats)).get("gps_errors", {}).get("ce90")
    return observed_at, ce90


def load_roads(args, crs, bounds, out_dir):
    """Drivable road centerlines in the raster CRS, or None (-> mask fallback)."""
    if args.roads:
        return gpd.read_file(args.roads).to_crs(crs), f"centrelines:{os.path.basename(args.roads)}"
    if args.osm:
        cache = os.path.join(out_dir, "roads_osm.gpkg")
        if not os.path.exists(cache):
            import osmnx as ox
            ox.settings.cache_folder = os.path.join(out_dir, "osm_cache")  # keep raw Overpass responses with the run
            pad = 200  # meters beyond the raster
            box = gpd.GeoSeries.from_xy([bounds.left - pad, bounds.right + pad],
                                        [bounds.bottom - pad, bounds.top + pad], crs=crs).to_crs(4326)
            west, east = box.x.min(), box.x.max(); south, north = box.y.min(), box.y.max()
            ways = ox.features_from_bbox((west, south, east, north), tags={"highway": True})
            ways = ways[ways.geometry.geom_type.isin(["LineString", "MultiLineString"])].copy()
            for col in ("highway", "service", "name"):
                ways[col] = ways[col].astype(str) if col in ways else "nan"
            # drivable roads only; OSM explicitly tags parking-lot aisles, which we exclude
            drivable = ways["highway"].isin(DRIVABLE) & ~ways["service"].isin(["parking_aisle"])
            ways = ways.assign(drivable=drivable)[["highway", "service", "name", "drivable", "geometry"]]
            ways.reset_index(drop=True).to_file(cache, layer="osm_highways", driver="GPKG")
        ways = gpd.read_file(cache, layer="osm_highways")
        roads = ways[ways["drivable"]]
        if len(roads):
            return roads.to_crs(crs), (f"centrelines:OpenStreetMap ({len(roads)} drivable ways; "
                                       f"parking aisles, footways and paths excluded)")
        print("no drivable OpenStreetMap roads in this extent; falling back to the model road mask")
    return None, "model road mask (fallback: cannot separate parking lots from roads)"


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("scoring_dir", help="Folder with classmap.tif + confidence.tif (score_tiles_seg.py output)")
    ap.add_argument("model_dir", help="Model folder with labels.txt + export_info.json (provenance)")
    ap.add_argument("out_dir")
    ap.add_argument("--source-id", help="Identifier of the source orthophoto (default: scoring folder name)")
    ap.add_argument("--odm-dir", help="ODM dataset folder (capture time, GPS error)")
    ap.add_argument("--roads", help="Road centerline file (GPKG/SHP/GeoJSON) for the road filter")
    ap.add_argument("--osm", action="store_true", help="Download OpenStreetMap drivable roads for the road filter")
    ap.add_argument("--road-tol-m", type=float, default=5.0, help="Max footprint-to-centerline distance (m)")
    ap.add_argument("--simplify-px", type=float, default=1.5, help="Polygon simplification tolerance in pixels")
    ap.add_argument("--observed-at", help="Override capture time (ISO 8601) when no ODM metadata exists (e.g. tests)")
    args = ap.parse_args()
    os.makedirs(args.out_dir, exist_ok=True)

    labels = [l.strip() for l in open(os.path.join(args.model_dir, "labels.txt")) if l.strip()]
    lid = {n: i for i, n in enumerate(labels)}
    info = json.load(open(os.path.join(args.model_dir, "export_info.json")))
    onnx_files = sorted(f for f in os.listdir(args.model_dir) if f.endswith(".onnx"))
    model_version = (f"{os.path.basename(os.path.normpath(args.model_dir))}"
                     f"|k={info.get('decision_thresholds_k', {})}"
                     f"|sha256:{sha256(os.path.join(args.model_dir, onnx_files[-1]))[:12]}" if onnx_files else "unknown")
    source_id = args.source_id or os.path.basename(os.path.normpath(args.scoring_dir))
    observed_at, ce90 = odm_metadata(args.odm_dir)
    observed_at = args.observed_at or observed_at
    uncertainty = round(max(ce90 or 0.0, GPS_FLOOR_M), 2)
    received_at = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")

    with rasterio.open(os.path.join(args.scoring_dir, "classmap.tif")) as ds:
        cls, T, crs, bounds = ds.read(1), ds.transform, ds.crs, ds.bounds
    with rasterio.open(os.path.join(args.scoring_dir, "confidence.tif")) as ds:
        conf = ds.read(1).astype(np.float32) / 250.0
    cell = abs(T.a)
    valid = cls != 255
    road_mask = np.isin(cls, [lid[c] for c in ROAD_CLASSES if c in lid])
    roads, road_method = load_roads(args, crs, bounds, args.out_dir)
    road_union = unary_union(list(roads.geometry)) if roads is not None and len(roads) else None
    kernel = np.ones((15, 15), np.uint8)

    rows = []
    for cname, rule in CLASS_RULES.items():
        if cname not in lid:
            continue
        mask = ((cls == lid[cname]) & valid).astype(np.uint8)
        n, comp, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        min_px = rule["min_m2"] / (cell * cell)
        for i in range(1, n):
            if stats[i, cv2.CC_STAT_AREA] < min_px:
                continue
            x0, y0, w, h = (int(v) for v in stats[i, :4])
            blob = comp[y0:y0 + h, x0:x0 + w] == i
            win_T = T * Affine.translation(x0, y0)
            polys = [shape(g) for g, v in features.shapes(blob.astype(np.uint8), mask=blob, transform=win_T) if v == 1]
            poly = unary_union(polys).simplify(args.simplify_px * cell, preserve_topology=True)
            pt = poly.representative_point()
            if road_union is not None:
                dist = float(poly.distance(road_union)); on_road = dist <= args.road_tol_m
            elif cname in ROAD_CLASSES:
                # mask fallback, road classes: a Road-Blocked blob *is* road by the model's own labelling
                # (its surroundings are debris/yards, so a ring test would wrongly drop it)
                dist = float("nan"); on_road = True
            else:  # mask fallback, other classes: share of a ring around the blob that the model labels as road
                pad = 8; ys, xs = slice(max(0, y0 - pad), y0 + h + pad), slice(max(0, x0 - pad), x0 + w + pad)
                b = comp[ys, xs] == i
                ring = cv2.dilate(b.astype(np.uint8), kernel).astype(bool) & ~b
                contact = float(road_mask[ys, xs][ring].mean()) if ring.any() else 0.0
                dist = float("nan"); on_road = contact >= 0.5
            rows.append({
                "report_id": str(uuid.uuid4()), "obstacle_id": "", "channel": "vision", "source_id": source_id,
                "received_at": received_at, "observed_at": observed_at or "", "type_guess": rule["type"],
                "cause_guess": "unknown", "passability_guess": rule["passability"],
                "location_uncertainty_m": uncertainty,
                "extraction_confidence": round(float(conf[y0:y0 + h, x0:x0 + w][blob].mean()), 4),
                "evidence_ref": f"{source_id}/classmap.tif#px={x0},{y0},{x0 + w},{y0 + h}",
                "model_or_parser_version": model_version, "class_label": cname,
                "footprint_area_m2": round(float(stats[i, cv2.CC_STAT_AREA]) * cell * cell, 2),
                "on_road": bool(on_road), "road_filter": road_method,
                "road_dist_m": None if np.isnan(dist) else round(dist, 2),
                "map_x": round(pt.x, 2), "map_y": round(pt.y, 2), "map_crs": crs.to_string(),
                "_footprint": poly, "_point": pt})

    def frame(sel, geom):
        if not sel:  # empty layer with the full schema: "no obstacles" must be an explicit, importable result
            cols = [k for k in SHP_ALIASES if k not in ("lon", "lat")] + (["lon", "lat"] if geom == "_point" else [])
            return gpd.GeoDataFrame({c: [] for c in cols}, geometry=[], crs=4326)
        recs = [{k: v for k, v in r.items() if not k.startswith("_")} for r in sel]
        g = gpd.GeoDataFrame(recs, geometry=[r[geom] for r in sel], crs=crs).to_crs(4326)
        if geom == "_point":
            g["lon"], g["lat"] = g.geometry.x.round(7), g.geometry.y.round(7)
        return g

    kept = [r for r in rows if r["on_road"]]
    dropped = [r for r in rows if not r["on_road"]]
    gpkg = os.path.join(args.out_dir, "obstacles.gpkg")
    if os.path.exists(gpkg):
        os.remove(gpkg)
    written = {}
    for layer, sel, geom in (("report_points", kept, "_point"), ("report_footprints", kept, "_footprint"),
                             ("filtered_out", dropped, "_point")):
        g = frame(sel, geom)
        gtype = {"_point": "Point", "_footprint": "Polygon"}[geom]
        g.to_file(gpkg, layer=layer, driver="GPKG", geometry_type=gtype)
        written[layer] = len(g)
        if layer != "filtered_out":  # exports for manual import (V2)
            shp_dir = os.path.join(args.out_dir, "shapefile"); os.makedirs(shp_dir, exist_ok=True)
            g.rename(columns=SHP_ALIASES).to_file(os.path.join(shp_dir, f"{layer}.shp"), driver="ESRI Shapefile",
                                                  geometry_type=gtype)
            g.to_file(os.path.join(args.out_dir, f"{layer}.geojson"), driver="GeoJSON", geometry_type=gtype)
            if geom == "_point":
                g.drop(columns="geometry").to_csv(os.path.join(args.out_dir, "report_points.csv"), index=False)
    # survey coverage (valid-pixel footprint): lets consolidation use "imaged here, nothing found" as clearing evidence
    cov = unary_union([shape(g) for g, v in features.shapes(valid.astype(np.uint8), mask=valid, transform=T) if v == 1])
    cov = cov.simplify(10 * cell, preserve_topology=True)
    gpd.GeoDataFrame([{"source_id": source_id, "observed_at": observed_at or "", "received_at": received_at,
                       "model_or_parser_version": model_version}], geometry=[cov], crs=crs).to_crs(4326) \
        .to_file(gpkg, layer="coverage", driver="GPKG", geometry_type="MultiPolygon" if cov.geom_type == "MultiPolygon" else "Polygon")
    written["coverage"] = 1
    with open(os.path.join(args.out_dir, "field_aliases.csv"), "w", newline="") as f:
        w = csv.writer(f); w.writerow(["report_field", "shapefile_field"]); w.writerows(SHP_ALIASES.items())

    summary = {"source_id": source_id, "raster_crs": crs.to_string(), "cell_m": cell, "road_filter": road_method,
               "road_tol_m": args.road_tol_m, "model": model_version, "observed_at": observed_at,
               "location_uncertainty_m": uncertainty, "candidates": len(rows), "kept_on_road": len(kept),
               "filtered_out": len(dropped), "layers": written,
               "by_type": {t: sum(r["type_guess"] == t for r in kept) for t in {r["type_guess"] for r in rows}}}
    json.dump(summary, open(os.path.join(args.out_dir, "conversion_summary.json"), "w"), indent=2)
    print(json.dumps({k: summary[k] for k in ("candidates", "kept_on_road", "filtered_out", "by_type", "road_filter")}, indent=1))
    for r in rows:
        d = "" if r["road_dist_m"] is None else f" road_dist {r['road_dist_m']} m"
        print(f"  {'KEEP' if r['on_road'] else 'DROP'} {r['class_label']:<13} conf {r['extraction_confidence']:.2f} "
              f"area {r['footprint_area_m2']:6.1f} m2{d}")


if __name__ == "__main__":
    main()
