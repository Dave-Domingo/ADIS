"""Step 5 · Deliver: write the ADIS CSV package from a consolidation state (state.gpkg).

One folder any map or dashboard can read, offline or connected:
  obstacles.csv      every obstacle: status, confidence, footprint area, lat/lon, outline as WKT, readable labels
  eoc_active.csv     what the EOC map shows (status active)
  review_queue.csv   what a reviewer must decide; blank decision / reviewer / decided_at / note columns to fill in
  reports.csv        every detection behind the obstacles (evidence), with lat/lon and outline
  events.csv         audit trail: every status change and its reason
  adis_package.gpkg  the same as GIS layers (eoc_active, review_queue, held, cleared, obstacle_footprints, reports,
                     coverage);
                     review_queue is editable in QGIS and feeds back:  consolidate.py --decisions adis_package.gpkg
  *.geojson, shapefile/   the map layers for tools that want them
  thumbs/<id>.jpg    with --imagery: a crop of the drone imagery around each open obstacle, its outline drawn on
  updated.txt        time of this export; a GIS can watch it to reload the layers once per run

Labels match the CAS tables the SAS batch writes (sas/adis_process_batch.py), so VA and the GIS read the same words.

Usage: python pipeline/export_package.py --state STATE.gpkg [--out DIR] [--imagery DIR]
       (default DIR: <state folder>/package; --imagery: folder searched recursively for georeferenced .tif)
"""

import argparse
import datetime as dt
import glob
import os

import cv2
import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import rasterio
from rasterio.windows import from_bounds

from consolidate import SHP_ALIASES

STATUS_LABELS = {"active": "On EOC map", "verified": "On EOC map", "pending_review": "Review queue",
                 "reported": "Held (low confidence)", "cleared": "Cleared", "expired": "Expired", "rejected": "Rejected"}
SIMPLIFY_M = 0.3  # outline tolerance, well inside the 3 m location uncertainty
DECISION_FIELDS = ["decision", "reviewer", "decided_at", "note"]  # decision: verify | reject | clear | reopen
THUMB_MARGIN_M, THUMB_MIN_M, THUMB_PX = 10.0, 30.0, 420
OUTLINE_BGR = {"active": (40, 39, 214), "verified": (40, 39, 214), "pending_review": (18, 156, 243)}

README = """ADIS obstacle package
=====================
obstacles.csv      Every obstacle ADIS tracks. lat/lon = a point on the obstacle; footprint_wkt = its outline.
eoc_active.csv     Obstacles on the EOC map (confirmed, or seen often enough to publish).
review_queue.csv   Obstacles waiting for a person. Fill in decision (verify / reject / clear / reopen),
                   reviewer and note; the next ADIS run applies them.
reports.csv        The detections behind each obstacle (evidence).
events.csv         Audit trail: every status change and why.
adis_package.gpkg  The same as map layers for QGIS (other GIS such as ArcGIS should read it, untested). Edit review_queue there instead of the CSV if easier.
*.geojson, shapefile/   Map layers for other tools.
Coordinates: WGS 84 (EPSG:4326).
"""


def obstacle_table(state):
    """Obstacle points with lat/lon, outline WKT and display labels (same columns as KL_OBSTACLES in CAS)."""
    ob = gpd.read_file(state, layer="obstacles").to_crs(4326)
    fp = gpd.read_file(state, layer="obstacle_footprints").to_crs(4326)
    ob["lon"], ob["lat"] = ob.geometry.x.round(7), ob.geometry.y.round(7)
    ob = ob.merge(pd.DataFrame({"obstacle_id": fp["obstacle_id"], "footprint_wkt": fp.geometry.to_wkt()}),
                  on="obstacle_id", how="left")
    ob["status_label"] = ob["status"].map(STATUS_LABELS).fillna(ob["status"])
    ob["type_label"] = ob["type"].str.replace("_", " ").str.capitalize()
    ob["map_label"] = (ob["type_label"] + " · " + ob["status_label"] + " · conf " + ob["confidence"].round(2).astype(str)
                       + " · " + ob["obstacle_id"].str[:8])
    return ob, fp


def thumbnails(fp, status, imagery, out):
    """Crop of the drone imagery around each open obstacle with its outline: what the reviewer / EOC is looking at."""
    os.makedirs(out, exist_ok=True)
    rasters = []
    for f in glob.glob(os.path.join(imagery, "**", "*.tif"), recursive=True):
        with rasterio.open(f) as r:
            rasters.append((f, r.crs, r.bounds))
    made = 0
    for oid, geom in zip(fp["obstacle_id"], fp.geometry):
        if status.get(oid) not in OUTLINE_BGR:
            continue
        for f, crs, b in rasters:
            g = gpd.GeoSeries([geom], crs=fp.crs).to_crs(crs).iloc[0]
            c = g.centroid
            if not (b.left <= c.x <= b.right and b.bottom <= c.y <= b.top):
                continue
            x0, y0, x1, y1 = g.bounds
            half = max(THUMB_MIN_M, x1 - x0 + 2 * THUMB_MARGIN_M, y1 - y0 + 2 * THUMB_MARGIN_M) / 2
            box = (max(c.x - half, b.left), max(c.y - half, b.bottom), min(c.x + half, b.right), min(c.y + half, b.top))
            with rasterio.open(f) as r:
                win = from_bounds(*box, r.transform)
                scale = THUMB_PX / max(win.width, win.height)
                h, w = max(1, int(win.height * scale)), max(1, int(win.width * scale))
                img = r.read([1, 2, 3], window=win, out_shape=(3, h, w))
            img = cv2.cvtColor(np.ascontiguousarray(np.transpose(img, (1, 2, 0))), cv2.COLOR_RGB2BGR)
            for poly in getattr(g, "geoms", [g]):
                xy = np.asarray(poly.exterior.coords)
                px = np.stack([(xy[:, 0] - box[0]) / (box[2] - box[0]) * w,
                               (box[3] - xy[:, 1]) / (box[3] - box[1]) * h], 1).astype(np.int32)
                cv2.polylines(img, [px], True, OUTLINE_BGR[status[oid]], 2, cv2.LINE_AA)
            cv2.imwrite(os.path.join(out, f"{oid}.jpg"), img, [cv2.IMWRITE_JPEG_QUALITY, 85])
            made += 1
            break
    return made


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--state", required=True)
    ap.add_argument("--out")
    ap.add_argument("--imagery", help="Folder of georeferenced drone imagery (.tif) for obstacle photo crops")
    a = ap.parse_args()
    out = a.out or os.path.join(os.path.dirname(os.path.abspath(a.state)), "package")
    os.makedirs(os.path.join(out, "shapefile"), exist_ok=True)

    ob, fp = obstacle_table(a.state)
    utm = fp.estimate_utm_crs()
    fp["geometry"] = fp.geometry.to_crs(utm).simplify(SIMPLIFY_M).to_crs(4326)  # mask pixel steps -> clean outline
    ob["footprint_wkt"] = ob["obstacle_id"].map(dict(zip(fp["obstacle_id"], fp.geometry.to_wkt(rounding_precision=7))))
    active = ob[ob["status"].isin(["active", "verified"])]
    queue = ob[ob["status"] == "pending_review"].sort_values("confidence", ascending=False).copy()
    for c in DECISION_FIELDS:
        queue[c] = ""
    held = ob[ob["status"] == "reported"]
    cleared = ob[ob["status"] == "cleared"]
    open_ids = set(ob.loc[ob["status"].isin(["reported", "pending_review", "verified", "active"]), "obstacle_id"])
    footprints = fp[fp["obstacle_id"].isin(open_ids)].merge(
        ob[["obstacle_id", "status", "status_label", "type_label", "map_label"]], on="obstacle_id", how="left",
        suffixes=("_fp", ""))
    footprints = footprints[[c for c in footprints.columns if not c.endswith("_fp")]]

    reps = gpd.read_file(a.state, layer="reports").to_crs(4326)
    reps["geometry"] = reps.geometry.to_crs(utm).simplify(SIMPLIFY_M).to_crs(4326)
    pts = reps.geometry.to_crs(reps.estimate_utm_crs()).representative_point().to_crs(4326)
    reps_tab = pd.DataFrame(reps.drop(columns="geometry")).assign(lon=pts.x.round(7), lat=pts.y.round(7),
                                                                  footprint_wkt=reps.geometry.to_wkt(rounding_precision=7))
    events = pyogrio.read_dataframe(a.state, layer="events")

    csv = lambda df, name: pd.DataFrame(df).drop(columns="geometry", errors="ignore").to_csv(
        os.path.join(out, name), index=False, encoding="utf-8-sig")  # signature: Excel reads the labels right
    csv(ob, "obstacles.csv"); csv(active, "eoc_active.csv"); csv(queue, "review_queue.csv")
    csv(reps_tab, "reports.csv"); csv(events, "events.csv")

    gpkg = os.path.join(out, "adis_package.gpkg")  # layers are replaced in place: a GIS can keep the file open
    for name, g, kind in (("eoc_active", active, "Point"), ("review_queue", queue, "Point"), ("held", held, "Point"),
                          ("cleared", cleared, "Point"),
                          ("obstacle_footprints", footprints, "MultiPolygon"), ("reports", reps, "MultiPolygon")):
        gpd.GeoDataFrame(g, geometry="geometry", crs=4326).to_file(gpkg, layer=name, driver="GPKG",
                                                                    geometry_type=kind, promote_to_multi=kind != "Point")
    cov = gpd.read_file(a.state, layer="coverage")
    cov.to_crs(4326).to_file(gpkg, layer="coverage", driver="GPKG", geometry_type="MultiPolygon", promote_to_multi=True)

    for name, g in (("eoc_active", active), ("review_queue", queue), ("obstacle_footprints", footprints)):
        g = gpd.GeoDataFrame(g, geometry="geometry", crs=4326)
        g.to_file(os.path.join(out, f"{name}.geojson"), driver="GeoJSON")
        if name != "obstacle_footprints":
            g.drop(columns=["footprint_wkt"], errors="ignore").rename(columns=SHP_ALIASES).to_file(
                os.path.join(out, "shapefile", f"{name}.shp"), driver="ESRI Shapefile")
    thumbs = thumbnails(fp, dict(zip(ob["obstacle_id"], ob["status"])), a.imagery,
                        os.path.join(out, "thumbs")) if a.imagery else 0
    open(os.path.join(out, "README.txt"), "w", encoding="utf-8").write(README)
    print(f"package -> {out}: {len(ob)} obstacles ({len(active)} on the EOC map, {len(queue)} in review, "
          f"{len(held)} held), {len(reps_tab)} reports, {len(events)} events, {thumbs} photo crops")
    stamp(out)


def stamp(out):
    """Written last, after every layer: a GIS watching this file reloads once per run."""
    open(os.path.join(out, "updated.txt"), "w").write(dt.datetime.now().isoformat(timespec="seconds"))


if __name__ == "__main__":
    main()
