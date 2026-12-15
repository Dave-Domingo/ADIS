"""Phase 3 steps 3-4: leakage check, crop-sampling index, validation selections.

1. Leakage: no test image ID may appear in train or val (and train/val must not overlap).
2. Sampling index: for every training image, coordinates of Road-Blocked pixels and of any-road
   pixels (Road-Clear or Road-Blocked), subsampled on a 16-px grid, so training can centre crops on them.
   Saved as data/rescuenet_train/sampling_index.npz.
3. Validation selections (for evaluate_seg.py --selection):
   data/rescuenet_val/selection_val_all.csv   all 449 images
   data/rescuenet_val/selection_valfast.csv   every val image containing Road-Blocked + 50 others (fixed seed)

Usage: python build_sampling_index.py <data_root>     (data_root contains rescuenet_train/val/test)
"""

import csv
import glob
import os
import sys
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np

ROAD_CLEAR, ROAD_BLOCKED = 7, 8
GRID = 16  # subsample step in pixels; plenty for choosing crop centres


def ids(folder, suffix):
    return {os.path.basename(p)[: -len(suffix)] for p in glob.glob(os.path.join(folder, f"*{suffix}"))}


def read_mask(path):
    m = cv2.imread(path, cv2.IMREAD_UNCHANGED)
    return m[..., 0] if m.ndim == 3 else m


def main():
    root = sys.argv[1]
    tr, va, te = (os.path.join(root, d) for d in ("rescuenet_train", "rescuenet_val", "rescuenet_test"))

    # 1. leakage
    train_ids = ids(os.path.join(tr, "images"), ".jpg")
    val_ids = ids(os.path.join(va, "images"), ".jpg")
    test_ids = ids(os.path.join(te, "labels"), "_lab.png")
    train_lab = ids(os.path.join(tr, "labels"), "_lab.png")
    val_lab = ids(os.path.join(va, "labels"), "_lab.png")
    print(f"images: train {len(train_ids)}, val {len(val_ids)} | test IDs known: {len(test_ids)}")
    print(f"image/label pairing: train missing labels {len(train_ids - train_lab)}, val missing labels {len(val_ids - val_lab)}")
    overlaps = {"train-test": train_ids & test_ids, "val-test": val_ids & test_ids, "train-val": train_ids & val_ids}
    for k, v in overlaps.items():
        print(f"leakage {k}: {len(v)}")
    if any(overlaps.values()) or train_ids - train_lab or val_ids - val_lab:
        raise SystemExit("Leakage or pairing problem; stopping.")

    # 2. sampling index
    names = sorted(train_ids)

    def index_one(i):
        m = read_mask(os.path.join(tr, "labels", f"{i}_lab.png"))[::GRID, ::GRID]
        rb = np.argwhere(m == ROAD_BLOCKED).astype(np.int32) * GRID
        road = np.argwhere((m == ROAD_BLOCKED) | (m == ROAD_CLEAR)).astype(np.int32) * GRID
        return rb, road, read_mask(os.path.join(tr, "labels", f"{i}_lab.png")).shape

    with ThreadPoolExecutor(8) as ex:
        res = list(ex.map(index_one, names))
    rb_off = np.cumsum([0] + [len(r[0]) for r in res])
    road_off = np.cumsum([0] + [len(r[1]) for r in res])
    np.savez_compressed(os.path.join(tr, "sampling_index.npz"),
                        ids=np.array(names), shapes=np.array([r[2] for r in res], np.int32),
                        rb_yx=np.concatenate([r[0] for r in res]), rb_offsets=rb_off,
                        road_yx=np.concatenate([r[1] for r in res]), road_offsets=road_off, grid=GRID)
    n_rb = int((np.diff(rb_off) > 0).sum()); n_road = int((np.diff(road_off) > 0).sum())
    size = os.path.getsize(os.path.join(tr, "sampling_index.npz")) / 1e6
    print(f"sampling index: {len(names)} images, {n_rb} with Road-Blocked, {n_road} with any road ({size:.1f} MB)")

    # 3. validation selections
    rows = []
    for i in sorted(val_ids):
        m = read_mask(os.path.join(va, "labels", f"{i}_lab.png"))
        rows.append((i, 100 * float((m == ROAD_BLOCKED).mean()), 100 * float((m == ROAD_CLEAR).mean())))
    with open(os.path.join(va, "selection_val_all.csv"), "w", newline="") as f:
        w = csv.writer(f); w.writerow(["image", "group", "pct_road_blocked", "pct_road_clear"])
        for i, b, c in rows:
            w.writerow([i, "blocked" if b > 0 else "control", round(b, 3), round(c, 3)])
    blocked = [r for r in rows if r[1] > 0]
    others = [r for r in rows if r[1] == 0]
    rng = np.random.default_rng(0)
    pick = [others[k] for k in sorted(rng.choice(len(others), size=min(50, len(others)), replace=False))]
    with open(os.path.join(va, "selection_valfast.csv"), "w", newline="") as f:
        w = csv.writer(f); w.writerow(["image", "group", "pct_road_blocked", "pct_road_clear"])
        for i, b, c in blocked + pick:
            w.writerow([i, "blocked" if b > 0 else "control", round(b, 3), round(c, 3)])
    print(f"val selections: all {len(rows)} | val-fast {len(blocked) + len(pick)} ({len(blocked)} with Road-Blocked + {len(pick)} others)")


if __name__ == "__main__":
    main()
