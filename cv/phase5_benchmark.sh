#!/usr/bin/env bash
# Phase 5: final benchmark of the champion (run 1b epoch 7, Road-Blocked threshold k=2 baked into the ONNX).
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT"
PY=cv/.venv/Scripts/python.exe; M=cv/models/keylucent-b2-run1b-ep07; L=$M/labels.txt
F32=$M/segformer_1024x1024.onnx; F16=$M/segformer_1024x1024_fp16.onnx; B=cv/benchmarks
summ() { grep -E "Road-Blocked  |Road-Clear  |Vehicle  |mean IoU|CLEAR road|Blockage blobs|Images with" "$1"; }

echo "[1/5] fidelity check: fp16 on full val (expect RB IoU ~0.361 from calibration) $(date +%H:%M:%S)"
$PY -u cv/evaluate_seg.py data/rescuenet_val $F16 $L --device cuda --selection selection_val_all.csv --out-dir $B/champion_b2r1b_ep07_fp16_val_all > $B/champion_val_all.log 2>&1
summ $B/champion_val_all.log

echo "[2/5] TEST v1 (60, never seen): fp32 and fp16 $(date +%H:%M:%S)"
$PY -u cv/evaluate_seg.py data/rescuenet_test $F32 $L --device cuda --selection selection_v1.csv --out-dir $B/champion_b2r1b_ep07_fp32_test_v1 > $B/champion_test_v1_fp32.log 2>&1
$PY -u cv/evaluate_seg.py data/rescuenet_test $F16 $L --device cuda --selection selection_v1.csv --out-dir $B/champion_b2r1b_ep07_fp16_test_v1 > $B/champion_test_v1_fp16.log 2>&1
echo "-- fp32:"; summ $B/champion_test_v1_fp32.log; echo "-- fp16:"; summ $B/champion_test_v1_fp16.log
echo "-- baseline (frozen):"; summ $B/baseline_rbh227_segformer_v1/eval_log.txt

echo "[3/5] TEST v0 (16, continuity) $(date +%H:%M:%S)"
$PY -u cv/evaluate_seg.py data/rescuenet_test $F16 $L --device cuda --selection selection.csv --out-dir $B/champion_b2r1b_ep07_fp16_test_v0 > $B/champion_test_v0.log 2>&1
summ $B/champion_test_v0.log

echo "[4/5] paired bootstrap on TEST v1 (champion fp16 vs baseline) $(date +%H:%M:%S)"
$PY cv/paired_bootstrap.py $B/baseline_rbh227_segformer_v1/per_image.csv $B/champion_b2r1b_ep07_fp16_test_v1/per_image.csv \
    --name-a baseline --name-b champion --out $B/champion_b2r1b_ep07_fp16_test_v1/paired_vs_baseline.json

echo "[5/5] Brighton 2 cm orthophoto $(date +%H:%M:%S)"
D=odm/datasets/brighton_beach; O=$D/seg_2cm_champion
mkdir -p $O && cp -r $D/seg_2cm/tiles $D/seg_2cm/tile_manifest.csv $O/ 2>/dev/null
$PY cv/score_tiles_seg.py $O $F16 $L $D/cv_2cm/orthophoto_2cm.tif --device cuda 2>&1 | grep -v -i warn
$PY cv/detections_to_map.py $O $D/cv_2cm/orthophoto_2cm.tif --odm-dir $D 2>&1 | grep -v -i warn
for f in $B/champion_*.log; do mv "$f" "$(dirname $f)/$(basename $f .log | sed 's/^champion_//')_eval.log" 2>/dev/null; done
echo "[done] $(date +%H:%M:%S)"
