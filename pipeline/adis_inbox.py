"""ADIS inbox: the drone team's only interface. Drop imagery in a folder; ADIS scores it, consolidates it and rewrites
the package, and QGIS (or ArcGIS) on the EOC laptop reloads by itself. No commands, no connection.

  inbox/fast/     FAST LANE: single drone photos as they come off the aircraft (JPEG with the drone's GPS / altitude /
                  heading in EXIF, as DJI writes it), or any georeferenced GeoTIFF. Each photo is placed from its own
                  metadata (nadir footprint from height and the 35 mm focal length, turned north-up by the gimbal
                  heading), scored like the training photos, and the whole drop goes in as one flight.
  inbox/survey/   SLOW LANE: a folder of overlapping survey photos (copy the SD card folder in) -> OpenDroneMap
                  (Docker, odm/scripts/run_odm.ps1, 2 cm) -> validated orthophoto -> scored. A finished orthophoto
                  (GeoTIFF from ODM, Pix4D, DroneDeploy...) dropped here skips photogrammetry.

Then, for both: tiles -> champion model (GPU) -> road check -> V-4 batch -> gis/eoc_demo.py update (consolidation +
reviewer decisions + package + clearing order) under the one ADIS lock. A 4 cm copy of the imagery goes to
imagery/inbox/ for the reviewer. Originals move to inbox/processed/<run>/ (or inbox/failed/ with the reason).
inbox/status.json says what the inbox is doing; the ADIS review panel in QGIS shows it.

A file counts once its size stops changing (still copying otherwise); a survey folder once nothing in it has changed
for SURVEY_SETTLE_S. Photo times come from EXIF; without one, the scenario clock.

Run from the "SAS Hackathon" folder:  cv/.venv/Scripts/python.exe pipeline/adis_inbox.py [--once]
(or double-click data/eoc_demo/Start ADIS inbox.bat)
"""

import argparse
import datetime as dt
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time

import cv2
import geopandas as gpd
import numpy as np
import rasterio
from PIL import Image
from pyproj import CRS, Transformer
from rasterio.enums import Resampling
from rasterio.transform import from_origin

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gis"))
import eoc_demo  # noqa: E402  the demo deployment: state, package, lock, clock

PY = sys.executable
ROOT = eoc_demo.ROOT
INBOX = f"{ROOT}/inbox"
WORK = f"{ROOT}/inbox_work"
IMAGERY = f"{ROOT}/imagery/inbox"
ODM_DATASETS = "odm/datasets"
M = "cv/models/keylucent-b2-run1b-ep07"
ROADS = "data/network/panama_city/links.geojson"
PHOTO = (".jpg", ".jpeg")
GEOTIFF = (".tif", ".tiff")
SURVEY_IMAGES = (".jpg", ".jpeg", ".tif", ".tiff", ".png", ".dng")
MODEL_GSD = 0.02  # m/px the model saw in training (RescueNet); photos far off it are resampled to it
GSD_OK = (0.014, 0.03)
DIAG_35MM = 43.27  # mm: a 35 mm-equivalent focal length is defined on this frame diagonal
SURVEY_SETTLE_S, POLL_S = 20, 2
LOG = []


def status(state, **kw):
    """inbox/status.json: what the inbox is doing now, plus the last few lines of its log."""
    st = {"state": state, "updated": dt.datetime.now().isoformat(timespec="seconds"), **kw, "log": LOG[-8:]}
    tmp = f"{INBOX}/status.json.tmp"
    json.dump(st, open(tmp, "w"), indent=1)
    os.replace(tmp, f"{INBOX}/status.json")


def say(msg):
    line = f"{dt.datetime.now():%H:%M:%S}  {msg}"
    print(line, flush=True)
    LOG.append(line)


def run(*args):
    r = subprocess.run(list(args), capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"{os.path.basename(str(args[1] if args[0] == PY else args[0]))} failed:\n"
                           f"{(r.stdout or '')[-1500:]}\n{(r.stderr or '')[-1500:]}")
    return r.stdout


# ---- fast lane: one drone photo -> georeferenced orthophoto from its own metadata ----

def exif_place(path):
    """Centre (lon, lat), height above ground (m), heading (deg), 35 mm focal length, capture time from DJI-style
    EXIF + XMP. Raises if the photo carries no position."""
    im = Image.open(path)
    ex = im.getexif()
    gps, sub = ex.get_ifd(0x8825), ex.get_ifd(0x8769)
    if 2 not in gps or 4 not in gps:
        raise ValueError("no GPS position in the photo: the fast lane places photos from the drone's own EXIF")

    def deg(v, ref):
        d = float(v[0]) + float(v[1]) / 60 + float(v[2]) / 3600
        return -d if ref in ("S", "W") else d
    lat, lon = deg(gps[2], gps.get(1, "N")), deg(gps[4], gps.get(3, "E"))
    xmp = im.info.get("xmp") or b""
    xmp = xmp.decode("utf-8", "ignore") if isinstance(xmp, bytes) else str(xmp)

    def tag(name):
        m = re.search(rf'drone-dji:{name}="([-+0-9.]+)"', xmp)
        return float(m.group(1)) if m else None
    height = tag("RelativeAltitude")  # above the take-off point; GPSAltitude is above sea level
    if height is None and 6 in gps:
        height = float(gps[6])  # Panama City sits near sea level, so MSL is close to height above ground
    f35 = sub.get(0xA405)
    if not height or not f35:
        raise ValueError("photo has a position but no height / 35 mm focal length: can't size its footprint")
    heading = tag("GimbalYawDegree")
    heading = tag("FlightYawDegree") if heading is None else heading
    when = sub.get(0x9003)
    observed = None
    if when:
        off = sub.get(0x9011) or "+00:00"
        observed = dt.datetime.strptime(when, "%Y:%m:%d %H:%M:%S").isoformat() + off
    return {"lon": lon, "lat": lat, "height_m": height, "heading_deg": heading or 0.0, "f35_mm": float(f35),
            "observed_at": observed}


def photo_to_ortho(path, out):
    """Nadir photo -> north-up 4-band GeoTIFF at about the model's ground resolution (alpha 0 outside the frame)."""
    p = exif_place(path)
    rgb = cv2.cvtColor(cv2.imread(path), cv2.COLOR_BGR2RGB)
    h, w = rgb.shape[:2]
    gsd = p["height_m"] * DIAG_35MM / (p["f35_mm"] * math.hypot(w, h))
    alpha = np.full((h, w), 255, np.uint8)
    if not GSD_OK[0] <= gsd <= GSD_OK[1]:
        s = gsd / MODEL_GSD
        rgb = cv2.resize(rgb, (round(w * s), round(h * s)), interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC)
        alpha = cv2.resize(alpha, rgb.shape[1::-1], interpolation=cv2.INTER_NEAREST)
        h, w, gsd = rgb.shape[0], rgb.shape[1], MODEL_GSD
    if abs(p["heading_deg"]) > 0.5:  # image top points along the heading: turn it clockwise by that much
        rot = cv2.getRotationMatrix2D((w / 2, h / 2), -p["heading_deg"], 1.0)
        c, s = abs(rot[0, 0]), abs(rot[0, 1])
        nw, nh = int(h * s + w * c), int(h * c + w * s)
        rot[0, 2] += nw / 2 - w / 2
        rot[1, 2] += nh / 2 - h / 2
        rgb = cv2.warpAffine(rgb, rot, (nw, nh), flags=cv2.INTER_LINEAR, borderValue=0)
        alpha = cv2.warpAffine(alpha, rot, (nw, nh), flags=cv2.INTER_NEAREST, borderValue=0)
        h, w = nh, nw
    utm = CRS.from_epsg((32600 if p["lat"] >= 0 else 32700) + int((p["lon"] + 180) // 6) + 1)
    x, y = Transformer.from_crs(4326, utm, always_xy=True).transform(p["lon"], p["lat"])
    prof = dict(driver="GTiff", height=h, width=w, count=4, dtype="uint8", crs=utm, compress="deflate",
                transform=from_origin(x - w / 2 * gsd, y + h / 2 * gsd, gsd, gsd))
    with rasterio.open(out, "w", **prof) as d:
        d.write(np.transpose(rgb, (2, 0, 1)), [1, 2, 3])
        d.write(alpha, 4)
    return p["observed_at"], f"{p['lat']:.5f}, {p['lon']:.5f}, {p['height_m']:.0f} m up, {gsd * 100:.1f} cm/px"


def geotiff_time(path):
    with rasterio.open(path) as r:
        if r.crs is None:
            raise ValueError("GeoTIFF has no coordinate system: can't place it")
        t = r.tags().get("TIFFTAG_DATETIME")
    return dt.datetime.strptime(t, "%Y:%m:%d %H:%M:%S").isoformat() + "+00:00" if t else None


# ---- both lanes: orthophoto -> V-4 batch ----

def score(ortho, key, observed_at, odm_dir=None):
    d = f"{WORK}/{key}"
    run(PY, "cv/tile_orthophoto.py", ortho, f"{d}/scoring", "--tile", "1024", "--overlap", "256",
        "--raster-id", f"inbox/{key}")
    say(f"  {key}: scoring on the GPU...")
    run(PY, "cv/score_tiles_seg.py", f"{d}/scoring", f"{M}/segformer_1024x1024_fp16.onnx", f"{M}/labels.txt", ortho,
        "--device", "auto")
    out = f"{d}/batch"
    args = ["--odm-dir", odm_dir] if odm_dir else ["--observed-at", observed_at]
    run(PY, "cv/mask_to_features.py", f"{d}/scoring", M, out, "--source-id", f"inbox/{key}", "--roads", ROADS, *args)
    reviewer_copy(ortho, key)
    shutil.rmtree(f"{d}/scoring/tiles", ignore_errors=True)
    n = len(gpd.read_file(f"{out}/obstacles.gpkg", layer="report_points"))
    say(f"  {key}: {n} road obstacle(s) detected")
    return f"{out}/obstacles.gpkg"


def reviewer_copy(ortho, key):
    """4 cm JPEG copy for the reviewer's map and photo crops (the full-size orthophoto stays in the work folder)."""
    os.makedirs(IMAGERY, exist_ok=True)
    with rasterio.open(ortho) as src:
        f = max(1, round(0.04 / abs(src.transform.a)))
        prof = src.profile | {"width": src.width // f, "height": src.height // f, "count": 3, "compress": "jpeg",
                              "photometric": "ycbcr", "tiled": True, "transform": src.transform * src.transform.scale(f),
                              "nodata": None}
        prof.pop("blockxsize", None), prof.pop("blockysize", None)
        data = src.read([1, 2, 3], out_shape=(3, prof["height"], prof["width"]), resampling=Resampling.average)
    with rasterio.open(f"{IMAGERY}/{key}.tif", "w", **prof) as dst:
        dst.write(data)


# ---- slow lane: survey folder -> ODM ----

def docker_ok():
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def odm(folder, key):
    ds = f"{ODM_DATASETS}/{key}"
    os.makedirs(f"{ds}/images", exist_ok=True)
    for f in os.listdir(folder):
        if f.lower().endswith(SURVEY_IMAGES):
            shutil.copy(os.path.join(folder, f), f"{ds}/images/{f}")
    say(f"  {key}: OpenDroneMap is building the orthophoto (minutes, longer for big surveys)...")
    run("powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "odm/scripts/run_odm.ps1",
        "-Dataset", key, "-ResolutionCm", "2")
    return f"{ds}/odm_orthophoto/odm_orthophoto.tif", ds


# ---- the loop ----

def statuses():
    try:
        o = gpd.read_file(eoc_demo.STATE, layer="obstacles", ignore_geometry=True)
        return dict(zip(o["obstacle_id"], o["status"]))
    except Exception:
        return {}


def publish(batches, observed, key):
    """One ADIS run on the new batches, then what changed, in the EOC's terms."""
    before = statuses()
    say(f"  {key}: consolidating with what ADIS already knows...")
    eoc_demo.update(batches, max(t for t in observed if t) if any(observed) else None)
    after = statuses()
    moved = [(before.get(i), s) for i, s in after.items() if before.get(i) != s]
    n = lambda f: sum(1 for b, s in moved if f(b, s))  # noqa: E731
    parts = [f"{n(lambda b, s: s == 'active' and b)} confirmed by a repeat sighting",
             f"{n(lambda b, s: s == 'active' and not b)} new on the map",
             f"{n(lambda b, s: s == 'pending_review' and b in (None, 'reported'))} new for review",
             f"{n(lambda b, s: s == 'cleared')} cleared (flown again, nothing there)"]
    m = sum(s == "active" for s in after.values())
    q = sum(s == "pending_review" for s in after.values())
    say(f"{key}: " + (", ".join(p for p in parts if not p.startswith("0 ")) or "nothing new for the EOC") +
        f". EOC map {m}, review queue {q}; QGIS reloads on its own")


def done(paths, key, ok, why=""):
    dst = f"{INBOX}/{'processed' if ok else 'failed'}/{key}"
    os.makedirs(dst, exist_ok=True)
    for p in paths:
        shutil.move(p, os.path.join(dst, os.path.basename(p)))
    if why:
        open(os.path.join(dst, "why.txt"), "w", encoding="utf-8").write(why)


def stamp():
    return dt.datetime.now().strftime("%H%M%S")


def fast(files):
    key = f"fast_{dt.datetime.now():%Y%m%d}_{stamp()}"
    say(f"FAST LANE: {len(files)} file(s) -> {key}")
    status("working", lane="fast", item=key, step=f"{len(files)} photo(s)")
    batches, observed, ok, bad = [], [], [], []
    for i, f in enumerate(files):
        name = f"{key}_{i + 1:02d}_{os.path.splitext(os.path.basename(f))[0]}"
        try:
            if f.lower().endswith(GEOTIFF):
                ortho, t = f, geotiff_time(f)
            else:
                os.makedirs(f"{WORK}/{name}", exist_ok=True)
                ortho = f"{WORK}/{name}/ortho.tif"
                t, where = photo_to_ortho(f, ortho)
                say(f"  {name}: placed at {where}")
            status("working", lane="fast", item=key, step=f"scoring photo {i + 1} of {len(files)}")
            batches.append(score(ortho, name, t or eoc_demo.clock()))
            observed.append(t)
            ok.append(f)
        except Exception as e:
            say(f"  {name}: FAILED - {str(e).splitlines()[0]}")
            done([f], name, False, str(e))
            bad.append(f)
    if batches:
        status("working", lane="fast", item=key, step="consolidating")
        publish(batches, observed, key)
    done(ok, key, True)
    return key


def survey(item):
    key = f"survey_{os.path.splitext(os.path.basename(item))[0]}_{stamp()}"
    say(f"SURVEY LANE: {os.path.basename(item)} -> {key}")
    try:
        if os.path.isdir(item):
            if not docker_ok():
                say("  Docker isn't running: start Docker Desktop; the survey waits in the inbox (retry each minute)")
                status("waiting", lane="survey", item=key, step="needs Docker Desktop for photogrammetry")
                return None
            status("working", lane="survey", item=key, step="photogrammetry (OpenDroneMap)")
            ortho, odm_dir = odm(item, key)
            status("working", lane="survey", item=key, step="scoring the orthophoto")
            batch, t = score(ortho, key, None, odm_dir), None
        else:
            t = geotiff_time(item)
            status("working", lane="survey", item=key, step="scoring the orthophoto")
            batch = score(item, key, t or eoc_demo.clock())
        status("working", lane="survey", item=key, step="consolidating")
        publish([batch], [t], key)
        done([item], key, True)
    except Exception as e:
        say(f"  {key}: FAILED - {str(e).splitlines()[0]}")
        done([item], key, False, str(e))
    return key


def settled(paths, sizes):
    """Paths whose size (files) or newest change (folders) has held still since the last poll."""
    out = []
    now = time.time()
    for p in paths:
        if os.path.isdir(p):
            files = [os.path.join(r, f) for r, _, fs in os.walk(p) for f in fs]
            newest = max([os.path.getmtime(f) for f in files] + [os.path.getmtime(p)])
            n = sum(f.lower().endswith(SURVEY_IMAGES) for f in files)
            if n >= 5 and now - newest > SURVEY_SETTLE_S:
                out.append(p)
        else:
            try:
                s = os.path.getsize(p)
            except OSError:
                continue
            if s and sizes.get(p) == s:
                out.append(p)
            sizes[p] = s
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--once", action="store_true", help="process what is in the inbox now, then stop")
    a = ap.parse_args()
    eoc_demo.QUIET = True  # the operator sees the inbox's lines, not each stage's
    for d in ("fast", "survey", "processed", "failed"):
        os.makedirs(f"{INBOX}/{d}", exist_ok=True)
    say(f"ADIS inbox watching {os.path.abspath(INBOX)}")
    say("  fast\\    drone photos (GPS in EXIF) or GeoTIFFs, scored as they land")
    say("  survey\\  a folder of survey photos (OpenDroneMap first) or a finished orthophoto")
    status("idle")
    sizes, waiting, polls, beat = {}, {}, 0, time.time()
    while True:
        polls += 1
        if time.time() - beat > 10:  # heartbeat: the review panel shows "not running" when this goes stale
            prev = json.load(open(f"{INBOX}/status.json"))
            status(prev["state"], **{k: v for k, v in prev.items() if k not in ("state", "updated", "log")})
            beat = time.time()
        fast_in = [os.path.join(INBOX, "fast", f) for f in sorted(os.listdir(f"{INBOX}/fast"))
                   if f.lower().endswith(PHOTO + GEOTIFF)]
        survey_in = [os.path.join(INBOX, "survey", f) for f in sorted(os.listdir(f"{INBOX}/survey"))
                     if os.path.isdir(os.path.join(INBOX, "survey", f)) or f.lower().endswith(GEOTIFF)]
        ready = settled(fast_in, sizes)
        if ready and len(ready) == len(fast_in):  # a drop still copying waits for its last file: one flight, one run
            fast(ready)
            status("idle", last=LOG[-1])
        for s in settled(survey_in, sizes):
            if time.time() - waiting.get(s, 0) < 60:  # waiting for Docker: look again in a minute
                continue
            if survey(s) is None:
                waiting[s] = time.time()
            else:
                waiting.pop(s, None)
                status("idle", last=LOG[-1])
        if a.once and polls >= 2:
            break
        time.sleep(POLL_S)


if __name__ == "__main__":
    main()
