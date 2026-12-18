"""V-3 Detection (local fallback): score tiles with onnxruntime.

Matches the preprocessing of SAS's ESP ONNX example, so a future ESP project could reuse it.

The chain follows ESP's `onnx_object_detection` example:
  w_reader: letterbox -> BGR2RGB -> zero_one normalize -> NCHW
  w_score:  input 'images' [1,3,640,640] -> output 'output' [N,7]
  w_postprocess: row = [batch, x1, y1, x2, y2, class_id, score] in model pixels

Contract (docs/stage_contracts.md §4.3):
  detections.csv: tile_id, det_idx, label, class_id, score, x, y, w, h (tile-local px,
  top-left origin), model_name, model_version, scored_at

Usage:
  python score_tiles.py <tiling_dir> <model.onnx> <labels.txt> [--out detections.csv]
"""

import argparse
import csv
import datetime as dt
import os

import cv2
import numpy as np
from ort_util import make_session


def letterbox(img, size):
    """Resize keeping aspect ratio and pad to size x size (ESP 'letterbox'). Returns image, scale, pad."""
    h, w = img.shape[:2]
    scale = min(size / w, size / h)
    nw, nh = round(w * scale), round(h * scale)
    if (nw, nh) != (w, h):
        img = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LINEAR)
    pad_x, pad_y = (size - nw) // 2, (size - nh) // 2
    out = np.full((size, size, 3), 114, dtype=np.uint8)
    out[pad_y:pad_y + nh, pad_x:pad_x + nw] = img
    return out, scale, pad_x, pad_y


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("tiling_dir", help="Folder containing tile_manifest.csv")
    ap.add_argument("model")
    ap.add_argument("labels")
    ap.add_argument("--out", help="Default: <tiling_dir>/detections.csv")
    ap.add_argument("--device", default="auto", choices=["auto", "cuda", "cpu"])
    args = ap.parse_args()

    labels = [l.strip() for l in open(args.labels, encoding="utf-8") if l.strip()]
    sess = make_session(args.model, args.device)
    inp = sess.get_inputs()[0]
    size = inp.shape[2]
    model_name = os.path.splitext(os.path.basename(args.model))[0]
    scored_at = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")

    with open(os.path.join(args.tiling_dir, "tile_manifest.csv"), newline="") as f:
        tiles = list(csv.DictReader(f))

    out_rows = []
    for t in tiles:
        bgr = cv2.imread(os.path.join(args.tiling_dir, t["path"]))
        boxed, scale, pad_x, pad_y = letterbox(bgr, size)
        x = cv2.cvtColor(boxed, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        x = np.transpose(x, (2, 0, 1))[None]  # NCHW
        dets = sess.run(None, {inp.name: x})[0]

        cw, ch = int(t["width"]), int(t["height"])  # real content inside the padded tile
        for i, row in enumerate(dets):
            x1, y1, x2, y2 = row[1:5]
            # model pixels -> tile pixels (undo letterbox), clip to real content
            x1 = np.clip((x1 - pad_x) / scale, 0, cw); x2 = np.clip((x2 - pad_x) / scale, 0, cw)
            y1 = np.clip((y1 - pad_y) / scale, 0, ch); y2 = np.clip((y2 - pad_y) / scale, 0, ch)
            if x2 - x1 < 1 or y2 - y1 < 1:
                continue
            cls = int(row[5])
            out_rows.append({"tile_id": t["tile_id"], "det_idx": i,
                             "label": labels[cls] if cls < len(labels) else str(cls),
                             "class_id": cls, "score": round(float(row[6]), 4),
                             "x": round(float(x1), 1), "y": round(float(y1), 1),
                             "w": round(float(x2 - x1), 1), "h": round(float(y2 - y1), 1),
                             "model_name": model_name, "model_version": "esp-example-2026.09",
                             "scored_at": scored_at})

    out = args.out or os.path.join(args.tiling_dir, "detections.csv")
    fields = ["tile_id", "det_idx", "label", "class_id", "score", "x", "y", "w", "h",
              "model_name", "model_version", "scored_at"]
    with open(out, "w", newline="") as f:
        wr = csv.DictWriter(f, fieldnames=fields)
        wr.writeheader()
        wr.writerows(out_rows)
    print(f"{len(tiles)} tiles scored, {len(out_rows)} detections -> {out}")


if __name__ == "__main__":
    main()
