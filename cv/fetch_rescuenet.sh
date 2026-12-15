#!/usr/bin/env bash
# Phase 3 step 2: download RescueNet train + val (CC0, Figshare), verify MD5, extract, delete zips.
# Resumable: re-running continues partial downloads (curl -C -) and skips finished steps.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DL="$ROOT/data/downloads"; PY="$ROOT/cv/.venv/Scripts/python.exe"
mkdir -p "$DL"

fetch() {  # name file_id expected_bytes expected_md5
  local out="$DL/$1"
  if [ -f "$out.done" ]; then echo "[skip] $1 already downloaded and verified"; return 0; fi
  echo "[download] $1 ($(( $3 / 1000000 )) MB) started $(date +%H:%M:%S)"
  for attempt in 1 2 3 4 5 6 7 8; do
    curl -sSL --fail -C - --retry 5 --retry-all-errors -o "$out" "https://ndownloader.figshare.com/files/$2" && break
    echo "  attempt $attempt interrupted at $(stat -c %s "$out" 2>/dev/null || echo 0) bytes; resuming"; sleep 5
  done
  local got; got=$(stat -c %s "$out" 2>/dev/null || echo 0)
  if [ "$got" != "$3" ]; then echo "[error] $1 size $got != expected $3"; return 1; fi
  echo "[verify] $1 md5..."
  local md5; md5=$(md5sum "$out" | cut -d' ' -f1)
  if [ "$md5" != "$4" ]; then echo "[error] $1 md5 $md5 != expected $4"; return 1; fi
  touch "$out.done"; echo "[ok] $1 complete and verified $(date +%H:%M:%S)"
}

extract() {  # zip_name dest_root
  "$PY" - "$DL/$1" "$2" <<'EOF'
import os, sys, zipfile
zpath, dest = sys.argv[1], sys.argv[2]
n = {"images": 0, "labels": 0}
with zipfile.ZipFile(zpath) as z:
    for i in z.infolist():
        if i.is_dir(): continue
        kind = "labels" if "-label-img/" in i.filename else "images" if "-org-img/" in i.filename else None
        if kind is None: continue
        out = os.path.join(dest, kind, os.path.basename(i.filename))
        if os.path.exists(out) and os.path.getsize(out) == i.file_size: n[kind] += 1; continue
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with z.open(i) as src, open(out, "wb") as dst: dst.write(src.read())
        n[kind] += 1
print(f"[extract] {os.path.basename(zpath)} -> {dest}: {n['images']} images, {n['labels']} labels")
EOF
}

fetch segmentation-trainset.zip      40581458 18699171789 7ab79503e940de6301098a01a035a62f || exit 1
fetch segmentation-validationset.zip 40582916 2373908074  51360be8ea3f73233605a767801c9d1c || exit 1

extract segmentation-trainset.zip      "$ROOT/data/rescuenet_train" || exit 1
extract segmentation-validationset.zip "$ROOT/data/rescuenet_val"   || exit 1

tr=$(ls "$ROOT/data/rescuenet_train/images" | wc -l); vi=$(ls "$ROOT/data/rescuenet_val/images" | wc -l); vl=$(ls "$ROOT/data/rescuenet_val/labels" | wc -l)
echo "[counts] train images $tr (expect 3595) | val images $vi (expect 449) | val labels $vl (expect 449)"
if [ "$tr" = 3595 ] && [ "$vi" = 449 ] && [ "$vl" = 449 ]; then
  rm -f "$DL"/*.zip; echo "[cleanup] zips deleted (markers kept in data/downloads)"
else
  echo "[error] counts wrong; zips kept for inspection"; exit 1
fi
echo "[done] $(date +%H:%M:%S)"
