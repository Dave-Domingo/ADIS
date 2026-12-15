#!/usr/bin/env bash
# Generic post-training chain (D17 lesson: select on full val):
#   1. wait for <run> to finish  2. calibrate its 4 best epochs (raw full-val RB IoU) on full val
#   3. per-image counts for the winner at its k  4. paired bootstrap vs baseline and vs a reference model
# Usage: bash cv/run_selection_chain.sh <run_id> [<reference per_image csv> <reference name>]
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT"
PY=cv/.venv/Scripts/python.exe; RUN_ID=$1; RUN=cv/runs/$RUN_ID; REF=${2:-}; REF_NAME=${3:-reference}
until [ -f "$RUN/summary.json" ] || grep -q -E "Traceback|PAUSED|BUDGET reached mid-epoch" "$RUN/train.log" 2>/dev/null; do sleep 30; done
if [ ! -f "$RUN/summary.json" ]; then echo "[stop] training did not finish (paused/budget/error); see $RUN/train.log"; exit 1; fi
echo "[training finished] $(date +%H:%M:%S)"
EPOCHS=$($PY - "$RUN/metrics.csv" <<'EOF'
import csv, sys, os
rows = [r for r in csv.DictReader(open(sys.argv[1])) if r.get("rb_iou")]
kept = {int(d.split("_")[0][5:]) for d in os.listdir(os.path.join(os.path.dirname(sys.argv[1]), "best"))}
top = sorted((r for r in rows if int(r["epoch"]) in kept), key=lambda r: -float(r["rb_iou"]))[:4]
print(" ".join(str(int(r["epoch"])) for r in top))
EOF
)
echo "[candidates by raw full-val RB IoU] epochs $EPOCHS"
SELECTION=selection_val_all.csv bash cv/select_checkpoint.sh "$RUN_ID" $EPOCHS
WIN=$(cat "$RUN/selection/winner_val_all.txt"); CK=${WIN%%|*}; REST=${WIN#*|}; K=${REST%%|*}
echo "[per-image] $CK at k=$K $(date +%H:%M:%S)"
$PY -u cv/calibration_check.py "$CK" --selection selection_val_all.csv --per-image-factor "$K" --out "$RUN/selection/paired_winner.json" 2>&1 | grep "per-image"
PI=$(ls $RUN/selection/paired_winner_per_image_k*.csv | head -1)
echo "[paired vs baseline]"
$PY cv/paired_bootstrap.py cv/benchmarks/baseline_rbh227_val_all/per_image.csv "$PI" --name-a baseline --name-b "$RUN_ID" --out "$RUN/selection/paired_vs_baseline.json"
if [ -n "$REF" ]; then
  echo "[paired vs $REF_NAME]"
  $PY cv/paired_bootstrap.py "$REF" "$PI" --name-a "$REF_NAME" --name-b "$RUN_ID" --out "$RUN/selection/paired_vs_${REF_NAME}.json"
fi
echo "[done] $(date +%H:%M:%S)"
