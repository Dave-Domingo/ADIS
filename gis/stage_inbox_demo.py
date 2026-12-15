"""EXERCISE ONLY: the "next flight" for the inbox demo: three drone photos, staged as a DJI drone would write them
(GPS position, height, heading and capture time in EXIF / XMP), ready to drop into data/eoc_demo/inbox/fast/.

The photos are held-out RescueNet frames (never trained on) and their metadata is SIMULATED; ADIS places them from
that metadata alone, like any real drone photo, and the detections are the model's own.

  1_refly_east17.jpg      the EOC-approach scene again (East 17th Street, top of the review queue by stakes):
                          a repeat sighting, so ADIS confirms it with no reviewer and the clearing order changes
  2_new_shelter3.jpg      a blockage nobody has seen yet near Shelter 3: lands in the review queue
  3_clear_trunk.jpg       a clear road over a blockage the morning flights mapped: negative evidence, it comes off
                          the map; this one is flown at an angle, so ADIS turns it north-up from the gimbal heading

All three are dated FLIGHT_AT (after the reviewer's 22:00 clock; keep the time off screen).
Run from the "SAS Hackathon" folder:  cv/.venv/Scripts/python.exe gis/stage_inbox_demo.py
"""

import json
import math
import os

import cv2
import geopandas as gpd
import numpy as np
from PIL import Image
from pyproj import Transformer

import aftermath_flights as af

OUT = "data/eoc_demo/staged/next_flight"
FLIGHT_AT = "2026:10:10 22:30:00"
F35 = 24.0  # mm, a typical survey drone's wide camera
REFLY = "eoc"  # aftermath scene flown again
CLEAR_OVER = "r11"  # aftermath scene whose blockage the clear photo covers
NEW_TARGET = ("Shelter 3 approach", -85.6885, 30.1800)
ROAD_CLEAR = 7
TO_LL = Transformer.from_crs(af.EPSG, 4326, always_xy=True)


def height_for(w, h, gsd=af.CELL):
    return gsd * F35 * math.hypot(w, h) / 43.27  # inverse of the inbox's footprint sizing


def dms(v):
    v = abs(v)
    d = int(v)
    m = int((v - d) * 60)
    return (float(d), float(m), round((v - d - m / 60) * 3600, 4))


def write(src, dst, lon, lat, heading=0.0):
    im = Image.open(src)
    ex = Image.Exif()
    ex[0x010F], ex[0x0110] = "DJI", "SIMULATED metadata (ADIS exercise)"
    h_m = height_for(*im.size)
    ex[0x8825] = {1: "N" if lat >= 0 else "S", 2: dms(lat), 3: "E" if lon >= 0 else "W", 4: dms(lon), 5: 0,
                  6: round(h_m, 1)}
    sub = ex.get_ifd(0x8769)
    sub[0x9003], sub[0x9011], sub[0xA405] = FLIGHT_AT, "+00:00", int(F35)
    xmp = ('<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
           '<rdf:Description xmlns:drone-dji="http://www.dji.com/drone-dji/1.0/" '
           f'drone-dji:RelativeAltitude="+{h_m:.2f}" drone-dji:GimbalYawDegree="{heading:+.1f}" '
           f'drone-dji:FlightYawDegree="{heading:+.1f}"/></rdf:RDF></x:xmpmeta>')
    im.save(dst, exif=ex, xmp=xmp.encode(), quality=92)
    print(f"  {os.path.basename(dst)}: {lat:.5f}, {lon:.5f}, {h_m:.0f} m up, heading {heading:.0f}")


def centre_of(p, w, h):
    """Image centre (UTM) of an aftermath placement (north-up, origin = upper-left)."""
    return p["origin_x"] + w / 2 * af.CELL, p["origin_y"] - h / 2 * af.CELL


def clear_photo(used):
    """A held-out photo with a long clear road, no blocked road, few vehicles: (path, centroid px, bearing)."""
    best = None
    for d in af.POOLS:
        for f in sorted(os.listdir(f"{d}/images")):
            img = f[:-4]
            lab_p = f"{d}/labels/{img}_lab.png"
            if img in used or img in af.EXCLUDE or not os.path.exists(lab_p):
                continue
            lab = cv2.imread(lab_p, cv2.IMREAD_UNCHANGED)
            lab = lab[..., 0] if lab.ndim == 3 else lab
            if (lab == af.ROAD_CLASS).any() or (lab == 6).mean() > 0.002:
                continue
            share = (lab == ROAD_CLEAR).mean()
            if best is None or share > best[0]:
                best = (share, f"{d}/images/{f}", lab)
    _, path, lab = best
    ys, xs = np.nonzero(lab == ROAD_CLEAR)
    pts = np.stack([xs - xs.mean(), -(ys - ys.mean())], 1)
    e, nth = np.linalg.eigh(np.cov(pts.T))[1][:, -1]
    return path, (xs.mean(), ys.mean()), float(np.degrees(np.arctan2(e, nth)) % 180)


def main():
    os.makedirs(OUT, exist_ok=True)
    placements = json.load(open(f"{af.OUT}/placements.json"))
    used = {p["image_id"] for p in placements.values()}

    # 1. the same scene again
    p = placements[REFLY]
    src = f"{p['pool']}/images/{p['image_id']}.jpg"
    w, h = Image.open(src).size
    write(src, f"{OUT}/1_refly_east17.jpg", *TO_LL.transform(*centre_of(p, w, h)))

    # 2. a new blockage near Shelter 3, placed as the aftermath flights place theirs
    segs = gpd.read_file(af.ROADS).to_crs(af.EPSG)
    segs = segs[segs.highway.isin({"trunk", "primary", "secondary", "tertiary", "residential", "unclassified"})].copy()
    ends = [(np.asarray(g.coords)[0], np.asarray(g.coords)[-1]) for g in segs.geometry]
    segs["straight"] = [np.hypot(*(b - a)) / g.length if g.length else 0 for (a, b), g in zip(ends, segs.geometry)]
    segs["bearing"] = [float(np.degrees(np.arctan2(*(b - a))) % 180) for a, b in ends]
    segs = segs[(segs.length >= 70) & (segs.straight > 0.97)]
    pool = af.image_pool()
    pool = pool[~pool.image_id.isin(used)]
    af.TARGETS = [("next", NEW_TARGET[0], NEW_TARGET[1], NEW_TARGET[2], "once", None)]
    q = af.place(segs, pool)["next"]
    src = f"{q['pool']}/images/{q['image_id']}.jpg"
    w, h = Image.open(src).size
    write(src, f"{OUT}/2_new_shelter3.jpg", *TO_LL.transform(*centre_of(q, w, h)))

    # 3. a clear road over the blockage CLEAR_OVER mapped, turned to lie along that street (flown at an angle)
    c = placements[CLEAR_OVER]
    blob = af.blob_axis(f"{c['pool']}/labels/{c['image_id']}_lab.png")  # where that scene's blockage sits
    tx, ty = c["origin_x"] + blob[0][0] * af.CELL, c["origin_y"] - blob[0][1] * af.CELL
    src, (cx, cy), bearing = clear_photo(used | {q["image_id"]})
    w, h = Image.open(src).size
    heading = (c["street_bearing_deg"] - bearing) % 360  # ADIS turns the photo clockwise by the heading
    vx, vy = (cx - w / 2) * af.CELL, -(cy - h / 2) * af.CELL  # clear-road centre from the image centre, north-up
    t = math.radians(heading)
    rx, ry = vx * math.cos(t) + vy * math.sin(t), -vx * math.sin(t) + vy * math.cos(t)  # turned clockwise
    write(src, f"{OUT}/3_clear_trunk.jpg", *TO_LL.transform(tx - rx, ty - ry), heading=heading)
    open(f"{OUT}/README.txt", "w").write(__doc__)


if __name__ == "__main__":
    main()
