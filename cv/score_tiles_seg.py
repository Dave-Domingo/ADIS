"""V-3 Segmentation (local fallback): score tiles with a segmentation ONNX and split masks into blobs.

Same ESP-equivalent preprocessing as score_tiles.py (BGR -> RGB, 0-1, NCHW). The model is
expected to output 'class_map' [1,S,S] and 'confidence' [1,S,S] (see export_segformer_onnx.py).

Per tile, each obstacle class mask is split into connected components (blobs). Each blob is
written to detections.csv in the same contract as box detections (docs/stage_contracts.md §4.3):
bounding box in x/y/w/h (tile-local px) plus centroid_x, centroid_y, area_px, and a
road_contact diagnostic (share of the blob's surrounding ring classified as road).

Also writes, for QA:
  classmap.tif      full-raster class map, georeferenced like the source orthophoto
  confidence.tif    matching per-pixel confidence (max softmax probability x 250; 255 = no data)
  seg_preview.png   colourised class overlay (downscaled)
  class_stats.csv   share of valid pixels per class

Usage:
  python score_tiles_seg.py <tiling_dir> <model.onnx> <labels.txt> <orthophoto.tif>
"""

import argparse
import csv
import datetime as dt
import os

import cv2
import numpy as np
from ort_util import make_session
import rasterio

# Classes turned into blobs (obstacle candidates) and minimum blob area in m².
BLOB_CLASSES = {"Vehicle": 2.0, "Road-Blocked": 4.0}
ROAD_CLASSES = ("Road-Clear", "Road-Blocked")
PALETTE_RGB = [(0, 0, 0), (0, 0, 255), (20, 255, 20), (255, 215, 0), (255, 0, 0), (139, 0, 0),
               (128, 0, 128), (128, 128, 128), (255, 0, 255), (0, 100, 0), (0, 128, 255)]


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("tiling_dir")
    ap.add_argument("model")
    ap.add_argument("labels")
    ap.add_argument("raster", help="Source orthophoto (for cell size and georeferencing)")
    ap.add_argument("--out", help="Default: <tiling_dir>/detections.csv")
    ap.add_argument("--device", default="auto", choices=["auto", "cuda", "cpu"])
    args = ap.parse_args()

    labels = [l.strip() for l in open(args.labels, encoding="utf-8") if l.strip()]
    lid = {name: i for i, name in enumerate(labels)}
    road_ids = [lid[c] for c in ROAD_CLASSES if c in lid]
    sess = make_session(args.model, args.device)
    size = sess.get_inputs()[0].shape[2]
    model_name = os.path.splitext(os.path.basename(os.path.dirname(os.path.abspath(args.model))))[0]
    scored_at = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")

    with rasterio.open(args.raster) as ds:
        profile, W, H = ds.profile, ds.width, ds.height
        cell = abs(ds.transform.a)
        valid_full = (ds.read(4) > 0) if ds.count >= 4 else (ds.read_masks(1) > 0)
    full_cls = np.zeros((H, W), dtype=np.uint8)
    full_conf = np.zeros((H, W), dtype=np.uint8)  # max softmax probability x 250 (0-250), for V-4 feature confidence

    with open(os.path.join(args.tiling_dir, "tile_manifest.csv"), newline="") as f:
        tiles = list(csv.DictReader(f))
    overlap = 0
    if len(tiles) > 1:  # infer overlap from the grid spacing
        xs = sorted({int(t["x_off"]) for t in tiles})
        overlap = size - (xs[1] - xs[0]) if len(xs) > 1 else 0

    out_rows = []
    kernel = np.ones((15, 15), np.uint8)
    for t in tiles:
        x_off, y_off, cw, ch = (int(t[k]) for k in ("x_off", "y_off", "width", "height"))
        bgr = cv2.imread(os.path.join(args.tiling_dir, t["path"]))
        x = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        cls_map, conf = sess.run(None, {"images": np.transpose(x, (2, 0, 1))[None]})
        cls_map, conf = cls_map[0, :ch, :cw].astype(np.uint8), conf[0, :ch, :cw]
        valid = valid_full[y_off:y_off + ch, x_off:x_off + cw]
        cls_map[~valid] = 0

        # stitch the tile core (trim half the overlap on interior edges) into the full map
        m = overlap // 2
        l = m if x_off > 0 else 0; r = cw - (m if x_off + cw < W else 0)
        tp = m if y_off > 0 else 0; b = ch - (m if y_off + ch < H else 0)
        full_cls[y_off + tp:y_off + b, x_off + l:x_off + r] = cls_map[tp:b, l:r]
        full_conf[y_off + tp:y_off + b, x_off + l:x_off + r] = np.round(conf[tp:b, l:r] * 250).astype(np.uint8)

        road = np.isin(cls_map, road_ids)
        for cname, min_m2 in BLOB_CLASSES.items():
            if cname not in lid:
                continue
            mask = (cls_map == lid[cname]).astype(np.uint8)
            n, comp, stats, cents = cv2.connectedComponentsWithStats(mask, connectivity=8)
            for i in range(1, n):
                area_px = int(stats[i, cv2.CC_STAT_AREA])
                if area_px * cell * cell < min_m2:
                    continue
                bx, by, bw, bh = (int(v) for v in stats[i, :4])
                blob = comp == i
                ring = cv2.dilate(blob.astype(np.uint8), kernel).astype(bool) & ~blob
                road_contact = float(road[ring].mean()) if ring.any() else 0.0
                out_rows.append({"tile_id": t["tile_id"], "det_idx": len(out_rows), "label": cname,
                                 "class_id": lid[cname], "score": round(float(conf[blob].mean()), 4),
                                 "x": bx, "y": by, "w": bw, "h": bh,
                                 "model_name": model_name, "model_version": "hf:rbh227@onnx-export",
                                 "scored_at": scored_at,
                                 "centroid_x": round(float(cents[i][0]), 1), "centroid_y": round(float(cents[i][1]), 1),
                                 "area_px": area_px, "road_contact": round(road_contact, 3)})

    out = args.out or os.path.join(args.tiling_dir, "detections.csv")
    with open(out, "w", newline="") as f:
        wr = csv.DictWriter(f, fieldnames=list(out_rows[0].keys()) if out_rows else ["tile_id"])
        wr.writeheader()
        wr.writerows(out_rows)

    # QA outputs
    prof = {**profile, "count": 1, "dtype": "uint8", "nodata": 255, "compress": "deflate"}
    prof.pop("photometric", None)
    with rasterio.open(os.path.join(args.tiling_dir, "classmap.tif"), "w", **prof) as dst:
        dst.write(np.where(valid_full, full_cls, 255).astype(np.uint8), 1)
    with rasterio.open(os.path.join(args.tiling_dir, "confidence.tif"), "w", **prof) as dst:  # 0-250 = prob x 250
        dst.write(np.where(valid_full, full_conf, 255).astype(np.uint8), 1)
        dst.write_colormap(1, {i: (*c, 255) for i, c in enumerate(PALETTE_RGB)})

    n_valid = int(valid_full.sum())
    with open(os.path.join(args.tiling_dir, "class_stats.csv"), "w", newline="") as f:
        wr = csv.writer(f)
        wr.writerow(["class_id", "class", "pct_of_valid", "area_m2"])
        for i, name in enumerate(labels):
            px = int(((full_cls == i) & valid_full).sum())
            wr.writerow([i, name, round(100 * px / n_valid, 2), round(px * cell * cell, 1)])
            if px:
                print(f"  {name:<28} {100 * px / n_valid:6.2f}%  {px * cell * cell:8.1f} m²")

    with rasterio.open(args.raster) as ds:
        s = 1600 / max(W, H)
        rgb = ds.read([1, 2, 3], out_shape=(3, int(H * s), int(W * s)))
    base = np.transpose(rgb, (1, 2, 0)).astype(np.float32)
    small = cv2.resize(full_cls, (base.shape[1], base.shape[0]), interpolation=cv2.INTER_NEAREST)
    color = np.array(PALETTE_RGB, dtype=np.float32)[small]
    over = np.where((small > 0)[..., None], 0.45 * base + 0.55 * color, base).astype(np.uint8)
    cv2.imwrite(os.path.join(args.tiling_dir, "seg_preview.png"), cv2.cvtColor(over, cv2.COLOR_RGB2BGR))
    print(f"{len(tiles)} tiles scored, {len(out_rows)} blobs -> {out}")


if __name__ == "__main__":
    main()
