"""Time several ONNX segmentation models on the same images in one session (speed only: no labels, no metrics).

Uses evaluate_seg.predict (read image -> 1024 tiles with 256 overlap -> score -> stitch), the same path as the
benchmarks. One warm-up image per model is excluded. Writes a CSV of mean / median seconds per image.

Usage (from the "SAS Hackathon" folder):
  cv/.venv/Scripts/python.exe cv/time_models.py data/rescuenet_test selection_v1.csv cv/benchmarks/speed_same_session.csv \
      baseline=cv/models/rescuenet-segformer/segformer_1024x1024.onnx \
      champion=cv/models/keylucent-b2-run1b-ep07/segformer_1024x1024_fp16.onnx \
      challenger_b3=cv/models/adis-b3-balanced-ep27/segformer_1024x1024_fp16.onnx
"""

import argparse
import csv
import os
import statistics
import sys
import time

import cv2

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from evaluate_seg import predict  # noqa: E402
from ort_util import make_session  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("data_dir")
    ap.add_argument("selection")
    ap.add_argument("out_csv")
    ap.add_argument("models", nargs="+", help="name=path.onnx")
    ap.add_argument("--device", default="cuda")
    a = ap.parse_args()
    ids = [r["image"] for r in csv.DictReader(open(os.path.join(a.data_dir, a.selection)))]
    rows = []
    for spec in a.models:
        name, path = spec.split("=", 1)
        sess = make_session(path, a.device)
        provider = sess.get_providers()[0]
        predict(sess, cv2.imread(os.path.join(a.data_dir, "images", f"{ids[0]}.jpg")), 1024, 256)  # warm-up
        secs = []
        for i in ids:
            t0 = time.perf_counter()
            predict(sess, cv2.imread(os.path.join(a.data_dir, "images", f"{i}.jpg")), 1024, 256)
            secs.append(time.perf_counter() - t0)
        rows.append({"model": name, "file": path, "file_mb": round(os.path.getsize(path) / 1e6, 1), "provider": provider,
                     "images": len(secs), "sec_mean": round(statistics.mean(secs), 3),
                     "sec_median": round(statistics.median(secs), 3)})
        print(rows[-1], flush=True)
    with open(a.out_csv, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader(); w.writerows(rows)


if __name__ == "__main__":
    main()
