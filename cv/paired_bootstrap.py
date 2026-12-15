"""Paired bootstrap comparison of Road-Blocked IoU between two models on the same images.

Resamples images (with replacement), recomputes each model's pooled IoU from per-image tp/fp/fn, and reports
the distribution of the difference (B - A): mean, 95% interval, and the share of resamples where B > A.

Usage: python paired_bootstrap.py <per_image_A.csv> <per_image_B.csv> [--name-a baseline --name-b ours] [--n 10000]
Both files need columns image, rb_tp, rb_fp, rb_fn (evaluate_seg.py / calibration_check.py --per-image-factor).
"""

import argparse
import csv
import json

import numpy as np


def load(path):
    return {r["image"]: (int(r["rb_tp"]), int(r["rb_fp"]), int(r["rb_fn"])) for r in csv.DictReader(open(path))}


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("a"); ap.add_argument("b")
    ap.add_argument("--name-a", default="A"); ap.add_argument("--name-b", default="B")
    ap.add_argument("--n", type=int, default=10000); ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out")
    args = ap.parse_args()

    A, B = load(args.a), load(args.b)
    ids = sorted(set(A) & set(B))
    if len(ids) != len(A) or len(ids) != len(B):
        print(f"warning: {len(A)} vs {len(B)} images; comparing the {len(ids)} in common")
    a = np.array([A[i] for i in ids], np.float64); b = np.array([B[i] for i in ids], np.float64)
    iou = lambda m, idx: m[idx, 0].sum() / max(m[idx].sum(), 1)  # tp / (tp + fp + fn)
    full = np.arange(len(ids))
    ia, ib = iou(a, full), iou(b, full)
    rng = np.random.default_rng(args.seed)
    d = np.empty(args.n)
    for k in range(args.n):
        s = rng.integers(0, len(ids), len(ids))
        d[k] = iou(b, s) - iou(a, s)
    lo, hi = np.percentile(d, [2.5, 97.5])
    res = {"images": len(ids), f"iou_{args.name_a}": ia, f"iou_{args.name_b}": ib, "difference": ib - ia,
           "ci95": [lo, hi], f"p_{args.name_b}_better": float((d > 0).mean()), "resamples": args.n}
    print(f"{len(ids)} images | {args.name_a} IoU {ia:.3f} | {args.name_b} IoU {ib:.3f} | difference {ib - ia:+.3f}")
    print(f"95% interval of the difference: [{lo:+.3f}, {hi:+.3f}] | {args.name_b} better in {100 * (d > 0).mean():.1f}% of resamples")
    print("interpretation:", "real gap (interval excludes 0)" if (hi < 0 or lo > 0) else "not distinguishable from noise (interval includes 0)")
    if args.out:
        json.dump(res, open(args.out, "w"), indent=2)


if __name__ == "__main__":
    main()
