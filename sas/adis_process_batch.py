"""ADIS process batch: runs on the CAS server (gateway.runLang, launched by "ADIS process batch.sas").

  1. Champion model  <- SAS Model Manager (project PARAMS["project"]; champion's ONNX, labels, export info)
  2. New tiles       <- CAS table Public.KL_TILES (one self-describing row per tile; batches not yet processed)
  3. Score           -> cv/score_tiles_seg.py (same code as the field laptop), CPU on the CAS worker
  4. Measure & map   -> cv/mask_to_features.py with OpenStreetMap street centrelines (road check)
  5. Consolidate     -> the shared ADIS ledger (pipeline/ledger.py; adis_ledger.zip in My Folder, also written by the
                        field laptops through sas/sync_ledger.py): each newly scored flight is recorded there with a
                        run, then the state is replayed from the whole ledger, laptop decisions and flights included.
                        Imagery the ledger already holds (scored by a laptop) is not scored again; reset=1 scores
                        every tile again for the demo, but the ledger keeps the first copy of each flight
  6. Publish         -> CAS tables (session scope; the SAS program promotes + saves them):
                        KL_OBSTACLES, KL_REVIEW_QUEUE, KL_EVENTS, KL_BATCH_RUNS

The ADIS code files and the street file are read from the caller's SAS Content "My Folder". Expects a global
PARAMS dict: {"project": str, "reset": bool, "base": services base URL}.
"""

import base64
import csv
import datetime as dt
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import time

import numpy as np
import pandas as pd
import requests

P = globals().get("PARAMS", {})
BASE = P.get("base", "").rstrip("/").replace(":443", "")
H = {"Authorization": "Bearer " + os.environ["SAS_CLIENT_TOKEN"]}
WORK = "/tmp/adis"
PKGS = "/tmp/adis_pkgs"
CODE_FILES = ["score_tiles_seg.py", "ort_util.py", "mask_to_features.py", "consolidate.py", "ledger.py"]
ROADS_FILE = "panama_city_streets.geojson"
STATE_FILE = "adis_state.gpkg"
LEDGER_FILE = "adis_ledger.zip"
NODE = "sas-viya"


def log(msg):
    print(f"ADIS: {msg}", flush=True)


def get_json(path):
    r = requests.get(BASE + path, headers=H, timeout=60)
    r.raise_for_status()
    return r.json()


def my_folder_files():
    f = get_json("/folders/folders/@myFolder")
    items = get_json(f"/folders/folders/{f['id']}/members?limit=200")["items"]
    return f["id"], {m["name"]: m["uri"] for m in items if m.get("contentType") == "file"}


def download(uri, dest):
    r = requests.get(BASE + uri + "/content", headers=H, timeout=300)
    r.raise_for_status()
    open(dest, "wb").write(r.content)
    return r.content


def upload(folder_id, files, path, name):
    data = open(path, "rb").read()
    if name in files:  # replace the previous copy
        requests.delete(BASE + files[name], headers=H, timeout=60)
    r = requests.post(BASE + f"/files/files?parentFolderUri=/folders/folders/{folder_id}",
                      headers={**H, "Content-Type": "application/octet-stream",
                               "Content-Disposition": f'attachment; filename="{name}"'}, data=data, timeout=300)
    r.raise_for_status()


def run(args):
    env = {**os.environ, "PYTHONPATH": PKGS + os.pathsep + f"{WORK}/code"}
    p = subprocess.Popen([sys.executable, *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
                         cwd=f"{WORK}/code")
    t0 = time.time()
    while True:  # CAS ends a Python action that is silent for 60 s: say something while a long step runs
        try:
            out, err = p.communicate(timeout=20)
            break
        except subprocess.TimeoutExpired:
            log(f"  {args[0]} still running ({round(time.time() - t0)} s)")
    if p.returncode:
        raise RuntimeError(f"{args[0]} failed:\n{out[-1500:]}\n{err[-2500:]}")
    return out


def champion():
    proj = get_json("/modelRepository/projects?filter=eq(name,'{}')".format(P["project"].replace(" ", "%20")))["items"][0]
    m = get_json(f"/modelRepository/projects/{proj['id']}/champion")
    d = f"{WORK}/model"
    os.makedirs(d, exist_ok=True)
    for c in get_json(f"/modelRepository/models/{m['id']}/contents")["items"]:
        r = requests.get(BASE + f"/modelRepository/models/{m['id']}/contents/{c['id']}/content", headers=H, timeout=300)
        r.raise_for_status()
        open(f"{d}/{c['name']}", "wb").write(r.content)
    onnx = next(f for f in os.listdir(d) if f.endswith(".onnx"))
    sha = hashlib.sha256(open(f"{d}/{onnx}", "rb").read()).hexdigest()
    log(f"loaded champion '{m['name']}' from SAS Model Manager ({onnx}, sha256 {sha[:12]})")
    return d, f"{d}/{onnx}", m["name"], sha


def rebuild_raster(rows, out_dir):
    """Tiles of one raster -> tile folder + manifest + a georeferenced RGBA mosaic (for the scorer's georef)."""
    import rasterio
    from rasterio.transform import from_origin
    from PIL import Image
    rows = rows.astype({"width": int, "height": int, "tile_size": int})  # CAS returns numbers as doubles
    px, py = float(rows["px_size_x"].iloc[0]), float(rows["px_size_y"].iloc[0])
    x0, y0 = rows["ulx"].min(), rows["uly"].max()
    rows = rows.assign(x_off=((rows["ulx"] - x0) / px).round().astype(int),
                       y_off=((y0 - rows["uly"]) / abs(py)).round().astype(int))
    W = int((rows["x_off"] + rows["width"]).max()); Hh = int((rows["y_off"] + rows["height"]).max())
    os.makedirs(f"{out_dir}/tiles", exist_ok=True)
    mosaic = np.zeros((Hh, W, 4), np.uint8)
    man = []
    for i, r in enumerate(rows.itertuples()):
        raw = base64.b64decode(r.image_b64)
        name = f"tiles/tile_{i:05d}.png"
        open(f"{out_dir}/{name}", "wb").write(raw)
        rgb = np.array(Image.open(io.BytesIO(raw)).convert("RGB"))[:r.height, :r.width]
        mosaic[r.y_off:r.y_off + r.height, r.x_off:r.x_off + r.width, :3] = rgb[..., ::-1]  # tiles are BGR files
        mosaic[r.y_off:r.y_off + r.height, r.x_off:r.x_off + r.width, 3] = 255
        man.append({"tile_id": i, "source_raster_id": r.source_raster_id, "x_off": r.x_off, "y_off": r.y_off,
                    "width": r.width, "height": r.height, "valid_fraction": r.valid_fraction, "path": name})
    with open(f"{out_dir}/tile_manifest.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(man[0])); w.writeheader(); w.writerows(man)
    prof = dict(driver="GTiff", height=Hh, width=W, count=4, dtype="uint8", crs=rows["crs"].iloc[0],
                transform=from_origin(x0, y0, px, abs(py)), compress="deflate")
    with rasterio.open(f"{out_dir}/mosaic.tif", "w", **prof) as d:
        d.write(np.transpose(mosaic, (2, 0, 1)))
    return f"{out_dir}/mosaic.tif"


def main():
    t_all = time.time()
    os.makedirs(f"{WORK}/code", exist_ok=True)
    if not (os.path.exists(f"{PKGS}/rasterio") and os.path.exists(f"{PKGS}/cv2")):  # cv2: headless build (no X11 libs on CAS)
        r = subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--upgrade", "--target", PKGS, "rasterio",
                            "opencv-python-headless"], capture_output=True, text=True)
        log("installed rasterio + headless OpenCV for this CAS session" if r.returncode == 0 else
            f"package install failed: {r.stderr[-300:]}")
    sys.path.insert(0, PKGS)
    folder_id, files = my_folder_files()
    for f in CODE_FILES + [ROADS_FILE]:
        download(files[f], f"{WORK}/code/{f}")
    model_dir, onnx, model_name, sha = champion()

    sys.path.insert(0, f"{WORK}/code")
    from ledger import Ledger, norm_time
    led_dir = f"{WORK}/ledger"
    shutil.rmtree(led_dir, ignore_errors=True)
    if LEDGER_FILE in files:  # the shared record: SAS runs and every laptop that synced
        download(files[LEDGER_FILE], f"{WORK}/{LEDGER_FILE}")
        Ledger.unbundle(f"{WORK}/{LEDGER_FILE}", led_dir)
    led = Ledger(led_dir, NODE)
    bad = led.verify()
    if bad:
        raise RuntimeError("shared ledger failed its integrity check: " + "; ".join(bad[:5]))
    known = {e["key"] for e in led.entries() if e["kind"] == "batch"}
    log(f"ledger: {len(led.entries())} entries from {len({e['node'] for e in led.entries()})} node(s), "
        f"{len(known)} flights/batches already recorded")

    tiles = gateway.read_table({"name": "KL_TILES", "caslib": "Public"})  # noqa: F821  (provided by CAS)
    state = f"{WORK}/{STATE_FILE}"
    runs, done = [], set()
    if not P.get("reset") and gateway.table_exists("KL_BATCH_RUNS", "Public"):  # noqa: F821
        prev = gateway.read_table({"name": "KL_BATCH_RUNS", "caslib": "Public"})  # noqa: F821
        runs, done = prev.to_dict("records"), set(prev["batch_id"])
    batches = tiles[~tiles["batch_id"].isin(done)]
    log(f"{len(tiles)} tiles in Public.KL_TILES; {batches['batch_id'].nunique()} new batch(es), {len(batches)} tiles to score")

    for observed, grp in batches.groupby("observed_at", sort=True):
        new_keys = []
        for raster, rows in grp.groupby("source_raster_id", sort=True):
            src = raster.split("/")[-1]  # the reports' source_id, as on the laptops
            key = f"batch:{src}@{norm_time(observed)}"  # so the same flight has one key on every node
            if key in known and not P.get("reset"):
                log(f"{raster}: already in the ledger (scored on another node), not scored again")
                continue
            t0 = time.time()
            out = f"{WORK}/runs/{src}"
            ortho = rebuild_raster(rows.sort_values("tile_id"), out)
            log(f"scoring {len(rows)} tiles of {raster} (observed {observed})")
            run(["score_tiles_seg.py", out, onnx, f"{model_dir}/labels.txt", ortho, "--device", "cpu"])
            run(["mask_to_features.py", out, model_dir, f"{out}/features", "--source-id", src,
                 "--observed-at", observed, "--roads", ROADS_FILE])
            summ = json.load(open(f"{out}/features/conversion_summary.json"))
            if key not in known:  # a demo re-score of a recorded flight stays out: the first copy is the record
                new_keys.append(led.add_batch(f"{out}/features/obstacles.gpkg", key))
                known.add(key)
            runs.append({"batch_id": rows["batch_id"].iloc[0], "source_raster_id": raster, "observed_at": observed,
                         "tiles": len(rows), "reports": summ.get("kept_on_road", ""), "set_aside": summ.get("filtered_out", ""),
                         "seconds": round(time.time() - t0, 1), "model": model_name, "model_sha256": sha[:12],
                         "processed_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")})
            log(f"{raster}: {runs[-1]['reports']} report(s) in {runs[-1]['seconds']} s")
        if new_keys:
            led.add_run((dt.datetime.fromisoformat(observed) + dt.timedelta(hours=1)).isoformat(), new_keys)
            log(f"recorded flight at {observed} in the ledger ({len(new_keys)} batch(es))")

    # the state is the replay of the whole ledger: these flights plus everything the laptops synced
    for f in (state, state + ".runs.json"):
        if os.path.exists(f):
            os.remove(f)
    n = led.replay(state, consolidate="consolidate.py", runner=run, log=log)
    log(f"replayed {n} consolidation run(s) from the ledger")

    import geopandas as gpd
    if not os.path.exists(state):
        log("nothing to publish")
        return
    ob = gpd.read_file(state, layer="obstacles").to_crs(4326)
    fp = gpd.read_file(state, layer="obstacle_footprints").to_crs(4326)
    ob["lon"], ob["lat"] = ob.geometry.x.round(7), ob.geometry.y.round(7)
    ob = ob.merge(pd.DataFrame({"obstacle_id": fp["obstacle_id"], "footprint_wkt": fp.geometry.to_wkt()}),
                  on="obstacle_id", how="left")
    obstacles = pd.DataFrame(ob.drop(columns="geometry"))
    # display columns for SAS Visual Analytics
    obstacles["status_label"] = obstacles["status"].map({
        "active": "On EOC map", "verified": "On EOC map", "pending_review": "Review queue",
        "reported": "Held (low confidence)", "cleared": "Cleared", "expired": "Expired", "rejected": "Rejected"
    }).fillna(obstacles["status"])
    obstacles["type_label"] = obstacles["type"].str.replace("_", " ").str.capitalize()
    obstacles["map_label"] = (obstacles["type_label"] + " · " + obstacles["status_label"] + " · conf "
                              + obstacles["confidence"].round(2).astype(str) + " · "
                              + obstacles["obstacle_id"].str[:8])
    events = pd.DataFrame(gpd.read_file(state, layer="events"))
    review = obstacles[obstacles["status"] == "pending_review"].sort_values("confidence", ascending=False)
    for name, df in (("KL_OBSTACLES", obstacles), ("KL_REVIEW_QUEUE", review), ("KL_EVENTS", events),
                     ("KL_BATCH_RUNS", pd.DataFrame(runs))):
        df = df.copy()
        for c in df.columns:  # CAS-friendly types: text and numbers only
            if df[c].dtype == bool or df[c].dtype == object:
                df[c] = df[c].astype(str).replace({"None": "", "nan": ""})
        gateway.write_table(df, {"name": name, "caslib": "casuser"})  # noqa: F821
        log(f"wrote {name}: {len(df)} rows")
    upload(folder_id, files, state, STATE_FILE)
    led.bundle(f"{WORK}/{LEDGER_FILE}")
    upload(folder_id, files, f"{WORK}/{LEDGER_FILE}", LEDGER_FILE)
    log(f"ledger saved to My Folder: {len(led.entries())} entries")
    st = obstacles["status"].value_counts().to_dict()
    log(f"done in {round(time.time() - t_all)} s: {st.get('active', 0)} on the EOC map, "
        f"{st.get('pending_review', 0)} in review, {len(obstacles)} obstacles tracked")


main()
