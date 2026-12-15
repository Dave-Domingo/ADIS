# Computer vision recommendations & smoke-test plan

> **Working document from the hackathon (October 2026).** It is kept as written, apart from removed addresses and paths. It records plans as they stood at the time, and some planned parts were never built. For example, scoring in SAS Event Stream Processing was planned and later replaced by a batch run. The [README](../README.md) describes the finished system.

Running list of CV decisions and caveats. Check items off as they're resolved.

## Planned smoke test: Brighton Beach + local YOLOv7-tiny

Goal: prove tiles → detections → map coordinates end to end, using parked cars
as stand-in obstacles, **before** ESP is involved.

1. [x] Tiler: cut `odm/datasets/brighton_beach/odm_orthophoto/odm_orthophoto.tif` into 640×640 tiles + `tile_manifest.csv`
2. [x] Score tiles locally with onnxruntime using the same `yolov7-tiny_640x640.onnx` and preprocessing as the SAS ESP example
3. [x] Write `detections.csv` in the stage-3 contract (`docs/stage_contracts.md`)
4. [x] Convert to map coordinates (tile offset → full-raster pixel → geotransform) and export GeoJSON + report records
5. [ ] Verify in QGIS against a basemap (team to do; open `detections.geojson` over the orthophoto)

### How to run

```powershell
# from SAS Hackathon\  (venv: cv\.venv, Python 3.14; onnxruntime, opencv, rasterio, pyproj)
$PY = "cv\.venv\Scripts\python.exe"; $D = "odm\datasets\brighton_beach"; $O = "$D\cv_5cm"
& $PY cv\tile_orthophoto.py $D\odm_orthophoto\odm_orthophoto.tif $O
& $PY cv\score_tiles.py $O cv\models\yolov7-tiny\yolov7-tiny_640x640.onnx cv\models\yolov7-tiny\labels.txt
& $PY cv\detections_to_map.py $O $D\odm_orthophoto\odm_orthophoto.tif --odm-dir $D
```

Outputs per run folder: `tiles/`, `tile_manifest.csv`, `detections.csv`, `reports.csv`
(report records, §2.1), `detections.geojson` (WGS84 boxes), `preview.png`.

### Results (2026-10-13)

Ground truth: 6 parked cars visible in the orthophoto (none on a through-road).

| Run | Ortho | Tiles | Raw dets | After overlap merge | Cars found | Notes |
|---|---|---|---|---|---|---|
| `cv_5cm` | 5 cm, 2,120×1,764 | 16 | 15 | 8 | **0 / 6** | 2 adjacent cars boxed together as "person" (0.55); gazebo = "umbrella" |
| `cv_2cm` | 2 cm, 5,301×4,409 | 86 | 11 | 9 | **0 / 6** | 1 car boxed as "suitcase" (0.49); rest are rocks/shadows as person/giraffe/kite |
| Sanity: ESP example video frame (ground-level) | n/a | 1 | 2 | 2 | n/a | phone 0.91, apple 0.81, tight boxes → **pipeline is correct** |

**Verdict: the plumbing works; the stock model does not.**

| Stage | Verdict | Evidence |
|---|---|---|
| V-2 tiling | ✅ Works | Overlap + alpha skip behave as designed (13 empty tiles skipped at 2 cm) |
| V-3 scoring (ESP-equivalent) | ✅ Correct implementation | Sanity frame detects correctly; output signature matches ESP example |
| Overlap merge | ✅ Works | 15 → 8 at 5 cm; objects split across tiles merged (up to 4 tiles) |
| V-4 pixel → map | ✅ Consistent | Same objects land within ~0.15 m across the 5 cm and 2 cm runs |
| Report records | ✅ Populated | `observed_at` from ODM shot capture time (2016-06-23); uncertainty 3.0 m |
| **Recognition (COCO YOLOv7-tiny)** | ❌ **Unusable for nadir drone imagery** | 0/6 cars at both resolutions; resolution is not the fix |

### Segmentation test: RescueNet SegFormer (2026-10-13)

**Model:** `rbh227/rescuenet-segformer` (Hugging Face; SegFormer-B3, 64M params, 11 RescueNet
classes). Published alongside a "Bina Labs" demo app (BinaLab = RescueNet authors' lab).
**No license or model card. Do not ship it in the submission until terms are confirmed.**

**Export:** `cv/export_segformer_onnx.py` → `cv/models/rescuenet-segformer/segformer_1024x1024.onnx`
(257 MB, opset 17). ImageNet normalization, upsampling, softmax and argmax are folded into
the graph, so **ESP feeds it exactly like the YOLO example** (RGB 0–1, NCHW).
Outputs `class_map` (int64 [1,1024,1024]) and `confidence` (float32). ONNX vs PyTorch parity:
100% class agreement, max confidence diff 1.2e-7.

**Pipeline:** `tile_orthophoto.py --tile 1024 --overlap 256` → `score_tiles_seg.py` (blobs per
class, same `detections.csv` contract + `centroid_x/y`, `area_px`, `road_contact`) → `detections_to_map.py`.
QA outputs: `classmap.tif` (georeferenced class raster, opens in QGIS/ArcGIS), `seg_preview.png`, `class_stats.csv`.

| Run | Tiles | CPU time | Vehicles (6 cars) | Road-Blocked false positives | Class coverage |
|---|---|---|---|---|---|
| `seg_5cm` | 6 | 16 s | **0 / 6** | 0 | Road-Clear 24%, Background 75% (no trees found) |
| `seg_2cm` | 41 | 84 s | **5 / 6** (+6th partial: 1.1 m² in shadow, below 2 m² min) | **0** | Road-Clear 28%, Tree 23%, Vehicle 0.5% |

Vehicle blobs at 2 cm: confidence 0.88–0.94, areas 4.2–8.3 m² (real car ≈ 8 m²).

**Verdict: the segmentation path (P9) works on our own orthophoto, at the right resolution.**

### Segmentation findings → actions
1. **Resolution is decisive.** Nothing useful at 5 cm, strong at 2 cm (native GSD 1.58 cm).
   → For CV, build orthophotos at **~2 cm** (`run_odm.ps1 -ResolutionCm 2`), close to the
   training imagery's GSD. Proposed new default for the CV path.
2. **Compute scales with resolution.** 2 cm = ~7× the tiles of 5 cm; ~2 s per 1024² tile on this
   laptop's CPU. Rough planning number: 1 km² at 2 cm ≈ 4,000+ tiles ≈ 2+ h on CPU →
   **GPU (ESP CUDA) needed for realistic areas.** Measure ESP throughput.
3. **Tile size is a model parameter, not fixed at 640.** This model expects 1024² crops. The
   contract's "640×640" becomes "tile = model input size" (recorded in `export_info.json`).
4. **Road filter (P11) needs more than the mask.** RescueNet labels parking lots as Road-Clear,
   so all parked cars got `road_contact` 0.56–1.0. The mask alone can't tell "parked in a lot"
   from "blocking a through-road". → P11 should use **road centerlines (e.g. OSM)**:
   vehicle within N m of a drivable centerline. `Road-Blocked` blobs are already road-specific.
5. **Road-Blocked recall is untested.** Brighton has no damage, so this run proves "no false
   alarms", not "finds blockages". → Next test: a few post-disaster images (RescueNet/FloodNet
   validation set) with known Road-Blocked pixels.
6. **Tile seams:** tree regions show blocky edges where neighbouring tiles disagree. Cosmetic
   for obstacles; fixable by probability blending across overlaps (the demo does this), but
   ESP scores tiles independently, so keep the blob + merge approach.

### Evaluation: RescueNet test set (2026-10-13)

**Purpose:** measure Road-Blocked performance against hand labels. **Evaluation only, no training.**
**Data:** official RescueNet **test** split (Figshare, **CC0**). All 450 masks (7 MB) used to select
16 images (82 MB) via HTTP range reads (`cv/remote_zip.py`), not the 2.4 GB zip:
4 mixed (blocked + clear road), 8 blocked (spread light→heavy), 4 controls (clear road + vehicles, no blockage).
Selection and stats: `data/rescuenet_test/selection.csv`, `label_stats.csv`.
**Method:** `cv/evaluate_seg.py`, the same 1024² / 256 overlap tiling and ONNX as the pipeline.
Outputs in `data/rescuenet_test/eval/` (`metrics.json`, `per_image.csv`, `<id>_compare.jpg`).
CPU: ~37 s per 4000×3000 image (~1.9 s/tile).

| Metric | Road-Blocked | Road-Clear | Vehicle |
|---|---|---|---|
| Pixel IoU | **0.34** | 0.62 | 0.71 |
| Pixel precision | 0.64 (0.88 on "blocked" group) | 0.83 | 0.79 |
| Pixel recall | **0.42** | 0.72 | 0.88 |

Mean IoU over classes present: 0.62.

| Operational view | Result |
|---|---|
| Labelled blockages found (blob ≥ 25% covered) | **9 / 14** |
| Predicted blockage blobs that are real | **12 / 20** |
| Blocked scenes flagged (> 0.5% px) | **11 / 12** |
| Clean controls falsely flagged | **1 / 4** (16% of image) |
| Blocked-road pixels called **clear** (dangerous miss) | **13.5%** |
| Clear-road pixels called blocked (false alarm) | 9.7% |

Per-image range is wide: IoU 0.86–0.89 on clean road-with-debris scenes (12131, 12280),
0.0 on two mixed scenes (11401, 12306).

**Failure modes seen in the comparison images:**
1. **Tile-shaped false alarms** (control 12382): whole square tile regions of sandy, debris-strewn
   parking lot predicted Road-Blocked. Hard tile edges show the decision is made per tile with
   limited context.
2. **Debris-covered lots vs roads** (11401): RescueNet labels mark debris-covered open lots as
   Road-Blocked; the model is inconsistent about them. Part of the pixel error is label ambiguity,
   not road-blockage misses.
3. **Blocked called clear (13.5%)** is the costliest error for an EOC: a closed road shown as open.

**Verdict:** good enough as a **triage / review-queue** signal (flags 11/12 blocked scenes; 88%
precision on scenes with clear blockages). **Not good enough to auto-publish closures** (40% of
flagged blobs false, 36% of blockages missed). This matches the design: vision reports enter
as `pending_review` unless confidence is high (§3.2).

### Evaluation findings → actions (ranked by cost)
1. **Road-centerline filter (P11) targets the main false-alarm mode.** Requiring a Road-Blocked
   blob to intersect a drivable centerline (OSM) removes lot/yard false alarms like 12382.
   Cheap, no training. Needs the road network anyway for network impact.
2. **Confidence threshold on Road-Blocked.** The ONNX already outputs per-pixel confidence. Sweep
   blob mean-confidence vs precision/recall on these 16 images to set auto-publish vs review bands. Cheap.
3. **Reduce tile artifacts:** larger overlap, or export class probabilities and blend across
   overlaps in the stitch step. Moderate.
4. **Fine-tune our own model on RescueNet train (CC0)** → owned weights, plus the SAS ML story
   (option C: DLPy in Viya; option B: PyTorch → Model Manager). **Success bar = beat these
   numbers on the same 16 images** (Road-Blocked IoU 0.34, blob recall 9/14, precision 12/20, 1/4 false controls).

### Findings → actions (box detection, COCO YOLOv7-tiny)
1. **A drone-trained model is mandatory, not optional.** Ground-level COCO models fail top-down even on cars at 2 cm. Next experiment: segmentation on RescueNet/FloodNet (P9 de-risk step 2–3). An aerial vehicle detector (e.g. VisDrone-trained) is optional and only for a vehicle demo.
2. **A detection is not an obstacle.** All 6 cars are parked off the road. Before `type_guess = vehicle_on_road` is valid, V-4 needs a **road-overlap filter** (detection footprint vs road network/road mask). With the segmentation path, RescueNet `Road-Clear`/`Road-Blocked` classes provide that mask directly. Until then, `type_guess` in `reports.csv` is provisional.
3. **Location uncertainty:** ODM's `gps_errors.ce90` (0.91 m here) measures internal fit, not absolute accuracy. V-4 uses `max(ce90, 3.0 m)` for consumer GNSS without GCPs. Revisit if GCPs or RTK are used.
4. **Resolution:** native GSD was 1.58 cm, but ODM defaulted to 5 cm. Pick the orthophoto resolution to match the training data's GSD once the model is chosen (`-ResolutionCm`).
5. **Score threshold is baked into the model** (end2end export, conf 0.35). It can't be tuned in ESP without re-exporting. Keep this in mind for our own model export.
6. ODM rerun failed writing `odm_report/report.pdf` while it was open in a viewer. The orthophoto was already written. Close the report before reruns.

## Recommendations

### Input / tiling
- **Tiles must be exactly 640×640.** Then the model reader's letterbox step is a no-op and box pixels map 1:1 to tile pixels. Pad edge tiles rather than resize.
- **Overlap tiles (~64–128 px)** so objects on tile edges aren't cut in half. Then de-duplicate boxes across overlaps *after* converting to full-raster coordinates.
- **3 bands, BGR order.** ODM orthophotos are RGBA. Drop alpha (band 4). The ESP reader applies BGR→RGB, so feed BGR (OpenCV order) or colors swap.
- **Skip mostly-empty tiles** (alpha = 0 outside the flown area) using `valid_fraction` in the manifest.
- **Match ground resolution (cm/px) to the training data.** Set it with ODM `-ResolutionCm`. Brighton is currently 5 cm/px.

### ESP pipeline (from sassoftware/esp-studio-examples `onnx_object_detection`, 2026.09 branch)
- Event key `id` = `tile_id`. Look up tile offsets from `tile_manifest.csv` outside ESP rather than threading extra fields through every window.
- `bbox_letterbox_to_original` in `w_postprocess` hardcodes **1280×720** (from the example video). Change it to the tile size (640).
- Raw output rows: `[batch, x1, y1, x2, y2, class_id, score]` in 640×640 letterbox pixels. Postprocess emits `Object_x/y/width/height/score/labels` arrays (tile-local, top-left origin).
- The example's annotate window references `Object_label`/`Object_w`/`Object_h`, but postprocess emits `Object_labels`/`Object_width`/`Object_height`. This **mismatch may break the annotate window**. Check it if annotation fails.
- Model export flags: `--end2end` (NMS in-model), `--topk-all 100 --conf-thres 0.35 --iou-thres 0.65 --img-size 640 640`.
- Requires ESP ≥ 2025.06. The model file lives on a persistent volume (admin may be needed).
- Open question: does the source window accept encoded PNG/JPEG blobs, or only raw (`wide`) frames like the video connector?

### Compute (confirmed 2026-10-13)
- ESP has **CUDA with 4 GB VRAM**, plus a **2-core CPU** fallback.
- YOLOv7-tiny (~6M params) at 640×640, batch 1, fits easily in 4 GB. Full YOLOv7 (~37M params) should also fit for inference at batch 1. Training will not fit on 4 GB, so train elsewhere.
- The 2-core CPU path will be slow; use it only if CUDA fails.
- If ONNX "doesn't run": check the execution provider (cuda vs cpu), the ONNX opset vs the ESP runtime version, and the model file path on the persistent volume.

### Model form: takeaway (2026-10-13) [Proposed]

**Target: semantic segmentation + blob splitting. Fallback: box detection.**

| Task | Output | Fit for us |
|---|---|---|
| Object detection | Boxes per object | Fine for compact objects (vehicles); poor for road stretches. Fallback. |
| Semantic segmentation | Class per pixel, no separate objects | **Matches the RescueNet/FloodNet labels** (`Road-Blocked`, `Road Flooded`). |
| Instance segmentation | Mask per individual object | Ideal in theory, but **needs per-instance labels that neither dataset has**. |

Semantic masks → connected components (each contiguous `Road-Blocked` blob =
one candidate obstacle) → centroid + optional polygon. This gives one
obstacle per blob without needing instance labels.

**SAS support (checked 2026-10-13):**
- **ESP:** no segmentation example in `esp-studio-examples` (2026.09). But the ONNX
  chain (Model Reader → Score → Python postprocess) is model-agnostic. The repo already
  runs three different output formats through it: detection (`onnx_object_detection`),
  pose (`onnx_pose_estimation`) and speech (`onnx_voice_transcription`, Whisper).
  For segmentation, only the Python postprocess changes (argmax → mask → blobs).
- **Viya training:** SAS DLPy (active, last push 2026-05) includes **UNet** and
  **ENet** (semantic segmentation) plus `save_to_onnx()` and ONNX export
  examples. This is a plausible SAS-native train → ONNX → ESP path.
  **Risk:** untested whether UNet's layers (Conv2DTranspose, Segmentation) export
  cleanly to ONNX, and whether the hackathon tenant has the deep learning action
  sets / GPU for training.

**De-risk order:**
1. Brighton + COCO YOLOv7-tiny smoke test (plumbing only; unchanged).
2. Run *any* pretrained segmentation ONNX through an ESP Score window with a custom
   postprocess. This proves ESP accepts segmentation within 4 GB VRAM.
   **Local half done (2026-10-13):** RescueNet SegFormer ONNX works in the local
   ESP-equivalent pipeline (see Segmentation test). **ESP half pending.**
3. Try DLPy UNet → `save_to_onnx()` on a small RescueNet/FloodNet subset.
4. If 2 or 3 fails: convert masks to boxes and train a detector (reuses the example pipeline).

### Model form: segmentation vs detection (background)
- **RescueNet and FloodNet are pixel-mask segmentation datasets with no bounding boxes.**
  The ESP example (and YOLOv7) is box detection. The key obstacle class, RescueNet
  `Road-Blocked`, is a *stretch of road*, not a compact object. Boxes around
  diagonal road stretches are poor geometry.
- Options:
  1. **Segmentation model** (e.g. U-Net/DeepLab, or YOLOv8-seg style) exported to ONNX → masks → polygons → centroid points for the obstacle record. Most faithful to the labels; needs custom ESP postprocessing (the example's box parser won't apply).
  2. **Convert masks to boxes** (connected components per class) → train a YOLO detector → reuse the ESP example pipeline almost as-is. Faster to integrate; coarser geometry.
- Either way, the obstacle record stores a **point** (§2.1). Polygons could feed
  ArcGIS polygon barriers later (they don't need snapping).
- Brighton smoke test is unaffected: it uses COCO YOLOv7-tiny on cars purely to test plumbing.
- Domain gap: both datasets are raw DJI Mavic Pro frames (RescueNet 3000×4000), not
  orthomosaics; GSD not stated. Expect to tune `-ResolutionCm` / tile scale to match.

### Model / training
- YOLOv7-tiny COCO (80 classes) is trained on ground-level photos, so it's **weak on top-down drone imagery**. Fine for plumbing tests (car/truck), not for the demo.
- Need an aerial / disaster-trained model for obstacle classes. **Verified 2026-10-13** (class lists in `stage_contracts.md` §2.3):
  - **RescueNet**: Hurricane Michael, 4,494 images, 11 classes incl. `Road-Blocked` (debris *or* flood; debris itself merged into background), split 3,595/449/450, Figshare DOI 10.6084/m9.figshare.c.6647354.v1. Dataset license to confirm.
  - **FloodNet**: Hurricane Harvey, 2,343 images, 10 classes incl. `Road Flooded`, CDLA-Permissive 1.0, github.com/BinaLab/FloodNet-Supervised_v1.0.
- Team intends to show **SAS Viya ML** for training. Verify whether Viya deep learning can train an object detector and **export ONNX** for ESP. If not: train locally/cloud and import ONNX into Viya model management.
- YOLOv7 is **GPL-3.0**. Fine for a hackathon; note it if the project continues.
