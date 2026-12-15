#!/usr/bin/env bash
# Phase 5 step 1: calibrate candidate checkpoints, pick the best (checkpoint, k) by best-calibrated
# Road-Blocked IoU (D16), and report it on the full validation set (Phase 4 gate).
#
# Usage: bash cv/select_checkpoint.sh <run_id> <epoch> [<epoch> ...]
#   SELECTION=selection_valfast.csv (default, run 1) or selection_val_all.csv (run 1b, D17: real class balance).
#   With SELECTION=selection_val_all.csv the calibration itself is on full val, so no separate gate pass is needed.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT"
PY=cv/.venv/Scripts/python.exe; RUN=cv/runs/$1; shift
SELECTION=${SELECTION:-selection_valfast.csv}; TAG=${SELECTION%.csv}; TAG=${TAG#selection_}
OUT=$RUN/selection; mkdir -p "$OUT"
for e in "$@"; do
  ck=$(ls -d $RUN/best/epoch$(printf %02d $e)_* | head -1)
  echo "[calibrate] $ck on $SELECTION $(date +%H:%M:%S)"
  $PY -u cv/calibration_check.py "$ck" --selection "$SELECTION" --out "$OUT/${TAG}_epoch$(printf %02d $e).json" 2>&1 | grep -E "^ +[0-9]+ |baseline"
done
WIN=$($PY - "$OUT" "$TAG" <<'EOF'
import json, glob, sys
best = None
for p in sorted(glob.glob(f"{sys.argv[1]}/{sys.argv[2]}_epoch*.json")):
    d = json.load(open(p))
    for r in d["results"]:
        if best is None or r["rb_iou"] > best[0]:
            best = (r["rb_iou"], d["checkpoint"], r["factor"], r)
r = best[3]
print(f"{best[1]}|{best[2]}|{best[0]:.4f}|P {r['rb_precision']:.3f} R {r['rb_recall']:.3f} RC {r['rc_iou']:.3f} "
      f"Veh {r['veh_iou']:.3f} found {r['blockages_found']}/{r['blockages_labelled']} "
      f"real {r['pred_blobs_real']}/{r['pred_blobs']} neg {r['negative_images_flagged']}/{r['negative_images']}")
EOF
)
echo "[winner] $WIN"
echo "$WIN" > "$OUT/winner_${TAG}.txt"
if [ "$SELECTION" != "selection_val_all.csv" ]; then
  CK=${WIN%%|*}
  echo "[full val] $(date +%H:%M:%S)"
  $PY -u cv/calibration_check.py "$CK" --selection selection_val_all.csv --out "$OUT/valall_winner.json" 2>&1 | grep -E "^ +[0-9]+ |baseline"
fi
echo "[gate reference] baseline full val: RB IoU 0.392 P 0.509 R 0.630 | RC 0.761 | Veh 0.730 | neg 55/386 | guardrails RC>=0.711 Veh>=0.680"
echo "[done] $(date +%H:%M:%S)"
