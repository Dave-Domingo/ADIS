#!/usr/bin/env bash
# Overnight chain for run 1b (D17): wait for training to finish, then select on full val (= gate number).
# Picks the 4 best epochs by raw full-val RB IoU from metrics.csv, calibrates them on full val.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT"
RUN=cv/runs/b2_run1b_rebalance
until [ -f "$RUN/summary.json" ] || grep -q -E "Traceback|PAUSED" "$RUN/train.log" 2>/dev/null; do sleep 30; done
if [ ! -f "$RUN/summary.json" ]; then echo "[stop] training did not finish (paused or error); see $RUN/train.log"; exit 1; fi
echo "[training finished] $(date +%H:%M:%S)"
EPOCHS=$(cv/.venv/Scripts/python.exe - "$RUN/metrics.csv" <<'EOF'
import csv, sys, os
rows = list(csv.DictReader(open(sys.argv[1])))
kept = {int(d.split("_")[0][5:]) for d in os.listdir(os.path.join(os.path.dirname(sys.argv[1]), "best"))}
top = sorted((r for r in rows if int(r["epoch"]) in kept), key=lambda r: -float(r["rb_iou"]))[:4]
print(" ".join(str(int(r["epoch"])) for r in top))
EOF
)
echo "[candidates by raw full-val RB IoU] epochs $EPOCHS"
SELECTION=selection_val_all.csv bash cv/select_checkpoint.sh b2_run1b_rebalance $EPOCHS
