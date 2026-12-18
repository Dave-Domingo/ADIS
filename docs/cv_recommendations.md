# Computer vision recommendations and smoke-test plan

> **Working document from the hackathon (October 2026).** Written by Claude under Dave Domingo's direction, as the team's working record during the event. Addresses and paths were removed, and the wording was edited for readability afterwards. Facts, numbers and decisions are unchanged. It records plans as they stood at the time, and some planned parts were never built. For example, scoring in SAS Event Stream Processing was planned and later replaced by a batch run. The [README](../README.md) describes the finished system.

This was the running list of computer vision decisions and caveats. Items were checked off as they were resolved.

## Planned smoke test: Brighton Beach with a local YOLOv7-tiny

The goal was to prove the path from tiles to detections to map coordinates, end to end, **before** ESP was involved. Parked cars stood in for obstacles.

1. [x] Tiler. Cut `odm/datasets/brighton_beach/odm_orthophoto/odm_orthophoto.tif` into 640×640 tiles and write `tile_manifest.csv`.
2. [x] Score the tiles locally with onnxruntime. Use the same `yolov7-tiny_640x640.onnx` and preprocessing as the SAS ESP example.
3. [x] Write `detections.csv` in the stage-3 contract (`docs/stage_contracts.md`).
4. [x] Convert to map coordinates (tile offset, then full-raster pixel, then geotransform). Export GeoJSON and report records.
5. [ ] Check the result in QGIS against a basemap by opening `detections.geojson` over the orthophoto. This was left to the team.

### How to run

```powershell
# from the repository root  (venv: cv\.venv, Python 3.14; onnxruntime, opencv, rasterio, pyproj)
$PY = "cv\.venv\Scripts\python.exe"; $D = "odm\datasets\brighton_beach"; $O = "$D\cv_5cm"
& $PY cv\tile_orthophoto.py $D\odm_orthophoto\odm_orthophoto.tif $O
& $PY cv\score_tiles.py $O cv\models\yolov7-tiny\yolov7-tiny_640x640.onnx cv\models\yolov7-tiny\labels.txt   # model files not included
& $PY cv\detections_to_map.py $O $D\odm_orthophoto\odm_orthophoto.tif --odm-dir $D
```

Each run folder gets `tiles/`, `tile_manifest.csv`, `detections.csv`, `reports.csv` (report records, §2.1), `detections.geojson` (WGS84 boxes) and `preview.png`.

### Results (2026-10-13)

The orthophoto shows 6 parked cars, and none of them is on a through-road.

| Run | Ortho | Tiles | Raw dets | After overlap merge | Cars found | Notes |
|---|---|---|---|---|---|---|
| `cv_5cm` | 5 cm, 2,120×1,764 | 16 | 15 | 8 | **0 / 6** | 2 adjacent cars boxed together as "person" (0.55). A gazebo came out as "umbrella". |
| `cv_2cm` | 2 cm, 5,301×4,409 | 86 | 11 | 9 | **0 / 6** | 1 car boxed as "suitcase" (0.49). The rest were rocks and shadows labeled person, giraffe or kite. |
| Sanity check: ESP example video frame (ground level) | n/a | 1 | 2 | 2 | n/a | Phone 0.91, apple 0.81, tight boxes. **The pipeline is correct.** |

**Result.** Every pipeline stage worked. The stock model could not recognize cars from above.

| Stage | Result | Evidence |
|---|---|---|
| V-2 tiling | ✅ Works | Overlap and alpha skipping behave as designed. 13 empty tiles were skipped at 2 cm. |
| V-3 scoring (ESP-equivalent) | ✅ Correct implementation | The sanity frame is detected correctly. The output signature matches the ESP example. |
| Overlap merge | ✅ Works | 15 became 8 at 5 cm. Objects split across up to 4 tiles were merged. |
| V-4 pixel to map | ✅ Consistent | The same objects land within about 0.15 m of each other in the 5 cm and 2 cm runs. |
| Report records | ✅ Populated | `observed_at` comes from the ODM shot capture time (2016-06-23). Uncertainty is 3.0 m. |
| **Recognition (COCO YOLOv7-tiny)** | ❌ **Unusable for top-down drone images** | 0 of 6 cars at both resolutions. Higher resolution does not fix it. |

### Segmentation test: RescueNet SegFormer (2026-10-13)

**Model.** `rbh227/rescuenet-segformer` on Hugging Face. It has 64M parameters, the size of a SegFormer-B4 although it was labeled B3, and the 11 RescueNet classes. It was published alongside a "Bina Labs" demo app. BinaLab is the lab of the RescueNet authors. **It has no license or model card, so it is used for comparison only and is not redistributed.**

**Export.** `cv/export_segformer_onnx.py` writes `cv/models/rescuenet-segformer/segformer_1024x1024.onnx` (257 MB, opset 17). ImageNet normalization, upsampling, softmax and argmax are folded into the graph. **ESP can therefore feed it exactly like the YOLO example** (RGB 0–1, NCHW). The outputs are `class_map` (int64 [1,1024,1024]) and `confidence` (float32). The ONNX and PyTorch versions agree on 100% of classes, with a maximum confidence difference of 1.2e-7.

**Pipeline.** `tile_orthophoto.py --tile 1024 --overlap 256` feeds `score_tiles_seg.py`. That script splits each class into blobs and writes the same `detections.csv` contract, plus `centroid_x/y`, `area_px` and `road_contact`. `detections_to_map.py` then places the blobs on the map. The QA outputs are `classmap.tif` (a georeferenced class raster that opens in QGIS or ArcGIS), `seg_preview.png` and `class_stats.csv`.

| Run | Tiles | CPU time | Vehicles (6 cars) | Road-Blocked false positives | Class coverage |
|---|---|---|---|---|---|
| `seg_5cm` | 6 | 16 s | **0 / 6** | 0 | Road-Clear 24%, Background 75% (no trees found) |
| `seg_2cm` | 41 | 84 s | **5 / 6** (the 6th was partial, 1.1 m² in shadow, below the 2 m² minimum) | **0** | Road-Clear 28%, Tree 23%, Vehicle 0.5% |

Vehicle blobs at 2 cm had confidence 0.88–0.94 and areas of 4.2–8.3 m². A real car is about 8 m².

**Result.** The segmentation path (P9) works on our own orthophoto at the right resolution.

### Segmentation findings and actions

1. **Resolution is decisive.** Nothing useful came out at 5 cm, and results were strong at 2 cm. The native GSD was 1.58 cm. Action: build orthophotos at **about 2 cm** for computer vision (`run_odm.ps1 -ResolutionCm 2`), close to the training images' GSD. This was proposed as the new default for the vision path.
2. **Compute grows with resolution.** 2 cm needs about 7× the tiles of 5 cm. Each 1024² tile takes about 2 s on this laptop's CPU. As a rough planning number, 1 km² at 2 cm is 4,000 or more tiles, which is 2 or more hours on CPU. **Realistic areas need a GPU (ESP CUDA).** Action: measure ESP throughput.
3. **Tile size is a model parameter.** It is not fixed at 640. This model expects 1024² crops. The contract's "640×640" becomes "tile = model input size", recorded in `export_info.json`.
4. **The road filter (P11) needs more than the mask.** RescueNet labels parking lots as Road-Clear, so every parked car got a `road_contact` of 0.56–1.0. The mask alone can't tell a car parked in a lot from one blocking a through-road. Action: P11 should use **road centerlines (for example from OSM)** and keep a vehicle only within N m of a drivable centerline. `Road-Blocked` blobs are already specific to roads.
5. **Road-Blocked recall is untested.** Brighton has no damage, so this run only shows the model raises no false alarms there. It says nothing about finding blockages. Action: test next on a few post-disaster images with known Road-Blocked pixels, from the RescueNet or FloodNet validation set.
6. **Tile seams.** Tree regions show blocky edges where neighboring tiles disagree. This is cosmetic for obstacles. Blending probabilities across overlaps would fix it, and the demo does this. ESP scores tiles independently, though, so the blob and merge approach stays.

### Evaluation: RescueNet test set (2026-10-13)

**Purpose.** Measure Road-Blocked performance against hand labels. **This was evaluation only, with no training.**

**Data.** The official RescueNet **test** split (Figshare, **CC0**). All 450 masks (7 MB) were used to select 16 images (82 MB). The images were fetched with HTTP range reads (`cv/remote_zip.py`) instead of downloading the 2.4 GB zip. The 16 are 4 mixed scenes (blocked and clear road), 8 blocked scenes (from light to heavy) and 4 controls (clear road and vehicles, no blockage). The selection and statistics are in `data/rescuenet_test/selection.csv` and `label_stats.csv`.

**Method.** `cv/evaluate_seg.py`, with the same 1024² tiling, 256 px overlap and ONNX model as the pipeline. The outputs were written to `data/rescuenet_test/eval/`. Only `per_image.csv` is in this repository. `metrics.json` and the `<id>_compare.jpg` images are not. On CPU it took about 37 s per 4000×3000 image, or about 1.9 s per tile.

| Metric | Road-Blocked | Road-Clear | Vehicle |
|---|---|---|---|
| Pixel IoU | **0.34** | 0.62 | 0.71 |
| Pixel precision | 0.64 (0.88 on the "blocked" group) | 0.83 | 0.79 |
| Pixel recall | **0.42** | 0.72 | 0.88 |

Mean IoU over the classes present was 0.62.

| Operational view | Result |
|---|---|
| Labeled blockages found (blob at least 25% covered) | **9 / 14** |
| Predicted blockage blobs that are real | **12 / 20** |
| Blocked scenes flagged (more than 0.5% of pixels) | **11 / 12** |
| Clean controls falsely flagged | **1 / 4** (16% of the image) |
| Blocked-road pixels called **clear** (dangerous miss) | **13.5%** |
| Clear-road pixels called blocked (false alarm) | 9.7% |

Results varied widely by image. IoU was 0.86–0.89 on clean road-with-debris scenes (12131, 12280) and 0.0 on two mixed scenes (11401, 12306).

**Failure modes seen in the comparison images.**

1. **Tile-shaped false alarms** (control 12382). Whole square tile regions of a sandy, debris-strewn parking lot were predicted Road-Blocked. The hard tile edges show that each tile is decided with limited context.
2. **Debris-covered lots and roads** (11401). RescueNet labels mark debris-covered open lots as Road-Blocked, and the model is inconsistent about them. Part of the pixel error comes from label ambiguity rather than missed road blockages.
3. **Blocked road called clear (13.5%).** For an EOC this is the costliest error, because a closed road is shown as open.

**Result.** The model is good enough as a **triage and review-queue** signal. It flagged 11 of 12 blocked scenes, with 88% precision on scenes with clear blockages. **It is not good enough to publish closures automatically.** 40% of flagged blobs were false, and 36% of blockages were missed. This matches the design, where vision reports enter as `pending_review` unless confidence is high (§3.2).

### Evaluation findings and actions, cheapest first

1. **A road-centerline filter (P11) targets the main false-alarm mode.** Requiring a Road-Blocked blob to intersect a drivable OSM centerline removes lot and yard false alarms like 12382. It is cheap and needs no training. The road network is needed for network impact anyway.
2. **A confidence threshold on Road-Blocked.** The ONNX already outputs per-pixel confidence. Sweep the blob mean confidence against precision and recall on these 16 images to set the auto-publish and review bands. This is cheap.
3. **Fewer tile artifacts.** Use a larger overlap, or export class probabilities and blend them across overlaps in the stitch step. This is moderate effort.
4. **Fine-tune our own model on the RescueNet training set (CC0).** This gives us our own weights and an end-to-end SAS workflow. Option C is DLPy in Viya. Option B is PyTorch into Model Manager. **The bar is to beat these numbers on the same 16 images** (Road-Blocked IoU 0.34, blob recall 9/14, precision 12/20, 1/4 false controls).

### Findings and actions for box detection (COCO YOLOv7-tiny)

1. **A model trained on drone images is required.** Ground-level COCO models fail from above, even on cars at 2 cm. Next experiment: segmentation on RescueNet or FloodNet (P9 de-risk steps 2–3). An aerial vehicle detector, for example one trained on VisDrone, is optional and only for a vehicle demo.
2. **A detection is not yet an obstacle.** All 6 cars are parked off the road. Before `type_guess = vehicle_on_road` is valid, V-4 needs a **road-overlap filter** that compares the detection footprint with the road network or road mask. On the segmentation path, the RescueNet `Road-Clear` and `Road-Blocked` classes provide that mask directly. Until then, `type_guess` in `reports.csv` is provisional.
3. **Location uncertainty.** ODM's `gps_errors.ce90` (0.91 m here) measures internal fit. It does not measure absolute accuracy. V-4 uses `max(ce90, 3.0 m)` for consumer GNSS without ground control points. Revisit this if ground control points or RTK are used.
4. **Resolution.** The native GSD was 1.58 cm, but ODM defaulted to 5 cm. Once the model is chosen, set the orthophoto resolution to match its training data's GSD (`-ResolutionCm`).
5. **The score threshold is built into the model** (end2end export, conf 0.35). ESP can't tune it without a re-export. Keep this in mind when exporting our own model.
6. An ODM rerun failed while writing `odm_report/report.pdf`, because the file was open in a viewer. The orthophoto had already been written. Close the report before rerunning.

## Recommendations

### Input and tiling

- **Tiles must be exactly 640×640.** The model reader's letterbox step then does nothing, and box pixels map 1:1 to tile pixels. Pad edge tiles instead of resizing them.
- **Overlap the tiles by about 64–128 px** so objects on tile edges aren't cut in half. Remove duplicate boxes across overlaps *after* converting to full-raster coordinates.
- **Use 3 bands in BGR order.** ODM orthophotos are RGBA, so drop alpha (band 4). The ESP reader converts BGR to RGB. Feed it BGR (OpenCV order), or the colors swap.
- **Skip mostly empty tiles,** where alpha is 0 outside the flown area, using `valid_fraction` in the manifest.
- **Match the ground resolution (cm per pixel) to the training data.** Set it with ODM's `-ResolutionCm`. Brighton is currently at 5 cm per pixel.

### ESP pipeline (not built) (from sassoftware/esp-studio-examples `onnx_object_detection`, 2026.09 branch)

- The event key `id` is the `tile_id`. Look up tile offsets from `tile_manifest.csv` outside ESP instead of passing extra fields through every window.
- `bbox_letterbox_to_original` in `w_postprocess` hardcodes **1280×720**, from the example video. Change it to the tile size (640).
- Raw output rows are `[batch, x1, y1, x2, y2, class_id, score]` in 640×640 letterbox pixels. Postprocess emits `Object_x/y/width/height/score/labels` arrays, local to the tile with a top-left origin.
- The example's annotate window references `Object_label`, `Object_w` and `Object_h`. Postprocess emits `Object_labels`, `Object_width` and `Object_height`. **This mismatch may break the annotate window.** Check it if annotation fails.
- Model export flags are `--end2end` (non-maximum suppression in the model) and `--topk-all 100 --conf-thres 0.35 --iou-thres 0.65 --img-size 640 640`.
- ESP 2025.06 or later is required. The model file lives on a persistent volume, which may need an administrator.
- Open question: does the source window accept encoded PNG or JPEG blobs, or only raw (`wide`) frames like the video connector?

### Compute (confirmed 2026-10-13)

- ESP has **CUDA with 4 GB of VRAM**, and a **2-core CPU** as a fallback.
- YOLOv7-tiny (about 6M parameters) at 640×640 and batch 1 fits easily in 4 GB. Full YOLOv7 (about 37M parameters) should also fit for inference at batch 1. Training will not fit in 4 GB, so training has to happen elsewhere.
- The 2-core CPU path will be slow. Use it only if CUDA fails.
- If the ONNX model doesn't run, check the execution provider (cuda or cpu), the ONNX opset against the ESP runtime version, and the model file path on the persistent volume.

### Model form (2026-10-13) [Proposed]

**Target: semantic segmentation with blob splitting. Fallback: box detection.**

| Task | Output | Fit for us |
|---|---|---|
| Object detection | Boxes per object | Fine for compact objects such as vehicles. Poor for stretches of road. Fallback. |
| Semantic segmentation | A class per pixel, with no separate objects | **Matches the RescueNet and FloodNet labels** (`Road-Blocked`, `Road Flooded`). |
| Instance segmentation | A mask per individual object | Ideal in theory, but **it needs per-instance labels, which neither dataset has**. |

Semantic masks are split into connected components. Each connected `Road-Blocked` blob is one candidate obstacle, with a centroid and an optional polygon. This gives one obstacle per blob without instance labels.

**SAS support (checked 2026-10-13).**

- **ESP.** `esp-studio-examples` (2026.09) has no segmentation example. The ONNX chain (Model Reader, Score, Python postprocess) does not depend on the model, though. The repository already runs three output formats through it: detection (`onnx_object_detection`), pose (`onnx_pose_estimation`) and speech (`onnx_voice_transcription`, Whisper). For segmentation, only the Python postprocess changes (argmax, then mask, then blobs).
- **Viya training.** SAS DLPy (active, last push 2026-05) includes **UNet** and **ENet** for semantic segmentation. It also has `save_to_onnx()` and ONNX export examples. This is a plausible path that stays in SAS, from training to ONNX to ESP. **Risk:** it is untested whether UNet's layers (Conv2DTranspose, Segmentation) export cleanly to ONNX. It is also unknown whether the hackathon tenant has the deep learning action sets and a GPU for training.

**De-risk order.**

1. Brighton smoke test with COCO YOLOv7-tiny. This tests plumbing only and is unchanged.
2. Run *any* pretrained segmentation ONNX through an ESP Score window with a custom postprocess. This proves ESP accepts segmentation within 4 GB of VRAM. **The local half was done on 2026-10-13.** The RescueNet SegFormer ONNX works in the local ESP-equivalent pipeline (see the segmentation test above). The ESP half was never done (ESP was not built).
3. Try DLPy UNet and `save_to_onnx()` on a small RescueNet or FloodNet subset.
4. If step 2 or 3 fails, convert masks to boxes and train a detector. This reuses the example pipeline.

### Model form: segmentation or detection (background)

- **RescueNet and FloodNet are pixel-mask segmentation datasets with no bounding boxes.** The ESP example and YOLOv7 do box detection. The key obstacle class, RescueNet `Road-Blocked`, is a *stretch of road* rather than a compact object. Boxes around diagonal stretches of road are poor geometry.
- There are two options.
  1. **A segmentation model** (for example U-Net, DeepLab or a YOLOv8-seg style model) exported to ONNX. Masks become polygons, and polygons become centroid points for the obstacle record. This is most faithful to the labels. It needs custom ESP postprocessing, because the example's box parser won't apply.
  2. **Convert masks to boxes** (connected components per class) and train a YOLO detector. This reuses the ESP example pipeline almost unchanged. It is faster to integrate, with coarser geometry.
- Either way, the obstacle record stores a **point** (§2.1). Polygons could later feed ArcGIS polygon barriers, which don't need snapping.
- The Brighton smoke test is unaffected. It uses COCO YOLOv7-tiny on cars only to test the plumbing.
- Domain gap. Both datasets are raw DJI Mavic Pro frames (RescueNet frames are 3000×4000) and not orthomosaics. Neither states its GSD. Expect to tune `-ResolutionCm` or the tile scale to match.

### Model and training

- YOLOv7-tiny COCO (80 classes) is trained on ground-level photos, so it is **weak on top-down drone images**. It is fine for plumbing tests on cars and trucks. It is not suitable for the demo.
- Obstacle classes need a model trained on aerial disaster images. **Verified 2026-10-13** (class lists in `stage_contracts.md` §2.3):
  - **RescueNet.** Hurricane Michael, 4,494 images, 11 classes including `Road-Blocked`. That class covers debris or flood, and debris itself is merged into background. Split 3,595/449/450. Figshare DOI 10.6084/m9.figshare.c.6647354.v1.
  - **FloodNet.** Hurricane Harvey, 2,343 images, 10 classes including `Road Flooded`. CDLA-Permissive 1.0. github.com/BinaLab/FloodNet-Supervised_v1.0.
- The team intended to show **SAS Viya machine learning** for training. Check whether Viya deep learning can train an object detector and **export ONNX** for ESP. If not, train locally or in the cloud and import the ONNX into Viya model management.
- YOLOv7 is **GPL-3.0**. That is fine for a hackathon. Note it if the project continues.
