# Computer vision model plan: training, evaluation, registry and deployment

> **Working document from the hackathon (October 2026).** Addresses and paths were removed, and the wording was edited for readability after the event. Facts, numbers and decisions are unchanged. It records plans as they stood at the time, and some planned parts were never built. For example, scoring in SAS Event Stream Processing was planned and later replaced by a batch run. The [README](../README.md) describes the finished system.

**Status.** Written on 2026-10-13. Each phase was logged below as it ran.

**Progress at the time of writing.** Phase 1 ✅. Phase 2 ✅ (2026-10-14, gates passed). Phase 3 in progress, with masks and statistics done and the 21 GB download running. **Phase 4 settings drafted and waiting for review.**

**SAS dependency.** Phases 1–5 are fully local. SAS (MCP, Model Manager, VA, ESP) is first needed in Phase 6.

**SAS access window.** Each team gets 12 hours a day. **Ours was 2 pm to 2 am local time.** Outside it, the tenant returns HTTP 502 at SAS Logon, as seen on the morning of 2026-10-14. SAS work (Phases 6–7 and MCP checks) has to happen inside the window. Local work (Phases 1–5) can happen any time.

**Scope.** The vision layer, model stage V-3 (`stage_contracts.md` §4.3). Detailed computer vision findings are in `cv_recommendations.md`. This document holds the plan and the experiment log.

Status tags are as in `stage_contracts.md`: **[Decided]**, **[Proposed]**, **[Open]**.

## Goal

Replace the borrowed baseline model with one **we trained**. Show a measurable **before and after improvement** on a frozen benchmark. Run the model through SAS for the demo, from the registry to ESP scoring.

## Starting point (baseline, frozen)

| Item | Value |
|---|---|
| Baseline model | `rbh227/rescuenet-segformer` (SegFormer-B3, 64M parameters, no licence), ONNX 257 MB |
| Frozen results | `cv/benchmarks/baseline_rbh227_segformer_2026-10-13/` |
| Benchmark v0 | 16 RescueNet **test** images (4 mixed, 8 blocked, 4 controls) |
| Road-Blocked | IoU 0.34 · precision 0.64 · recall 0.42 |
| Operational | blockages found 9/14 · flagged blobs real 12/20 · blocked scenes flagged 11/12 · controls falsely flagged 1/4 · blocked called clear 13.5% |
| Check on our own data | Brighton 2 cm orthophoto: 5/6 cars, 0 false Road-Blocked |

## Compute split [Proposed: P16]

| Task | Where | Why |
|---|---|---|
| ODM photogrammetry | Local Docker | Already working. SAS has no Docker (`NOXCMD`). |
| Training and fine-tuning | **Local GPU** (RTX 5070 Ti 16 GB, Blackwell sm_120) | Fast, with enough VRAM, and the training data stays local |
| Benchmark evaluations | **Local GPU** | Minutes per model |
| Model registry, versions, champion and challenger | **SAS Model Manager** | Governance and a before and after record |
| Before and after visuals | **SAS Visual Analytics** report from a CAS metrics table | Model Manager's built-in charts are for tabular models and don't suit segmentation |
| Live scoring | **SAS ESP** | Deployment target |
| Obstacle data, consolidation, network impact, review rules | **SAS CAS, networkOptimization, Intelligent Decisioning** | As in `stage_contracts.md` |
| *Stretch:* a challenger trained in SAS | CAS DLPy UNet | A comparison model trained in SAS |

### Local or SAS training (why P16)

| | Local GPU | SAS Viya (CAS deep learning or DLPy) |
|---|---|---|
| Speed | About 3–8 h per fine-tune (an estimate, to be measured) | Unknown GPU, 2 CAS workers |
| Training data | Stays local | About 19 GB into Viya, plus CAS memory |
| Architectures | Any (SegFormer is the same family as the baseline) | UNet, ENet, YOLO |
| ONNX export | PyTorch (proven in this project) | DLPy `save_to_onnx` (untested for UNet) |
| SAS story | Weaker for training, strong for governance and deployment | Strongest |
| Risk (18 days left) | Low | Medium to high |

## Phases

Each phase has a **gate**. The next phase starts only after the gate passes.

### Phase 1: Local GPU environment

- Switch `cv/.venv` to CUDA PyTorch (a CUDA 12.8+ build for Blackwell) and `onnxruntime-gpu`. This is about a 3 GB download, inside the project folder only.
- **Gate.** PyTorch and ONNX Runtime both see the GPU. A baseline re-run on the GPU reproduces the frozen benchmark v0 numbers. Small float differences are fine, with IoU within ±0.01.
- **Result (2026-10-14): ✅ passed.**
  - Environment: `torch 2.14.1+cu130` (CUDA 13.0, with `sm_120` supported) and `onnxruntime-gpu 1.31.0`, pinned in `cv/requirements.txt`. **torch and onnxruntime-gpu must share a CUDA major version.** The first attempt used torch cu128 (CUDA 12.8). ONNX Runtime is built for CUDA 13, so it silently fell back to the CPU.
  - Scripts now pick the GPU through `cv/ort_util.py` (`--device auto|cuda|cpu`) and print which provider runs.
  - Speed: **80 ms per 1024² tile on the GPU against 1,978 ms on the CPU (about 25×).** Benchmark v0 took **36 s in total (1.8 s per image), against about 10 min** on the CPU.
  - Reproduction: the largest metric difference from the frozen CPU baseline was **0.00006**. Blob and image-level results were identical. 3,222 of about 192M pixels changed class, from GPU rounding at boundaries. Results are in `cv/benchmarks/phase1_gpu_check_baseline/`.

### Phase 2: Benchmark v1 (larger, then frozen)

- Expand from 16 to about 60 RescueNet **test** images, using the same selection logic (mixed scenes, blocked scenes from light to heavy, and clean controls). That is about 320 MB through range reads.
- Keep v0 (16 images) for continuity. v1 becomes the headline before and after set.
- Re-score the baseline on v1 and freeze it as `cv/benchmarks/baseline_..._v1/`.
- **Gate.** The baseline v1 numbers are frozen before any training starts.
- **Result (2026-10-14): ✅ passed.** Frozen read-only in `cv/benchmarks/baseline_rbh227_segformer_v1/`.
  - **60 test images** (`data/rescuenet_test/selection_v1.csv`, including all 16 from v0). 9 are mixed, which is every mixed scene in the test split and fewer than the planned 15. 31 are blocked (1.0–32.5% blocked road, median 9.4%). 10 are clear-road controls. **10 are hard negatives**, a new group with heavy building damage and no labeled blockage, aimed at the false alarms from debris on open lots. The 44 new images came to 223 MB through range reads and were scored on the GPU in 2 min.
  - `evaluate_seg.py` gained `--selection`, a hard-negative group in the image-level score, and per-image Road-Blocked pixel counts (`rb_tp/rb_fp/rb_fn`) for paired comparisons.

  | Baseline | v0 (16 images) | **v1 (60 images)** |
  |---|---|---|
  | Road-Blocked IoU | 0.340 | **0.448** (95% CI 0.328–0.557) |
  | Precision / recall | 0.639 / 0.422 | 0.701 / 0.553 |
  | Blockages found | 9/14 | 37/53 (70%) |
  | Flagged blobs real | 12/20 | 46/74 (62%) |
  | Blocked scenes flagged | 11/12 | 33/40 |
  | No-blockage images falsely flagged | 1/4 | 4/20 (controls 2/10, hard negatives 2/10) |
  | Blocked called clear | 13.5% | 12.5% |

  - **Why v0 and v1 differ.** By chance, v0's 16 images were harder than average. 0.34 sits at the low edge of v1's confidence interval. This confirms the warning about small samples, and it is why v1 is the headline set.
  - **What this means for the success bar.** The interval is wide (±0.11). Improvement should therefore be judged with a **paired bootstrap on the same 60 images**, using the distribution of the IoU difference. Comparing two separate numbers isn't enough.

### Phase 3: Training data (plan waiting for approval, 2026-10-14)

**Size check (done 2026-10-14, metadata only).**

| Split | Use | Files | Size | Licence |
|---|---|---|---|---|
| Train (Figshare file 40581458) | Learn weights | 3,595 images and 3,595 masks | **18.70 GB** (images 18.65 GB, masks 48.5 MB) | CC0 |
| Validation (file 40582916) | Pick the best epoch and tune thresholds | 449 and 449 | **2.37 GB** | CC0 |
| Test | **Benchmark only, never trained or tuned on** | (60 already local) | n/a | CC0 |

Disk: 799 GB free on C:. The peak need is about 45 GB (zips plus extracted files), dropping to about 21 GB after the zips are deleted.

**Change from the original Phase 3 idea: no pre-cut crop set.** Pre-cutting 1024² crops was meant to shrink the data for CAS memory and for upload into Viya. With training done locally (D11), that reason is gone. Instead, the full-resolution images are kept and **random 1024² crops are cut during training**. Every epoch then sees different crops, which adds variety and reduces overfitting at no extra disk cost. The images are still **never shrunk**, because the scale must stay close to 2 cm. What gets precomputed instead is a small **sampling index**. It records where road and Road-Blocked pixels sit in each image, so training can aim a share of crops at the rare class.

**Steps.**

1. **Masks first (48.5 MB).** Download all 3,595 training masks in one byte-range request, as for the test set. Compute class-balance statistics, meaning the images and pixel share per class, especially Road-Blocked. This shows how strongly to weight blocked-road crops before downloading 18.7 GB.
2. **Full downloads.** The train zip (18.70 GB) and the validation zip (2.37 GB), resumable with `curl -C -`. At 100 Mbps this is about 30 min, and at 500 Mbps about 6 min. Extract to `data/rescuenet_train/` and `data/rescuenet_val/`, check the file counts, then delete the zips.
3. **Leakage check.** Confirm that none of the 450 test image IDs appear in train or validation.
4. **Sampling index.** For each training image, store the coordinates of road and Road-Blocked pixels (downsampled) in one small file, `data/rescuenet_train/sampling_index.npz`.
5. **Crop policy** (proposed, with final numbers set from the step 1 statistics). Each training crop is 1024² at native resolution. About 50% are centered on a random Road-Blocked pixel (if the image has any), about 25% on a random road pixel, and about 25% anywhere. Flips and 90° rotations are added, because top-down images have no fixed "up".
6. **Gate.** Downloads verified, no test IDs in train or validation, class statistics and sampling index written, and disk use recorded.

**Step 1 result: masks (done 2026-10-14).** All 3,595 training masks are in `data/rescuenet_train/labels/` (49.3 MB, one range request). Per-image statistics are in `data/rescuenet_train/label_stats.csv`.

| Class | Share of pixels | Images containing it |
|---|---|---|
| Background | 52.5% | 94.7% |
| Tree | 22.1% | 46.8% |
| Water | 8.1% | 34.9% |
| Road-Clear | 6.9% | 55.3% |
| Buildings (4 damage levels) | 8.4% combined | 20–42% each |
| **Road-Blocked** | **1.6%** | **561 images (15.6%)**. Over 5%: 425. Over 10%: 187. |
| Vehicle | 0.3% | 37.7% |
| Pool | 0.06% | 7.3% |

- Image sizes are 4000×3000 and 4056×3040, from two camera modes. Cropping during training handles both.
- **Uniformly random 1024² crops contain any Road-Blocked only 6.2% of the time.** Without biased sampling the model would rarely see a blockage. This confirms the 50% share of crops centered on Road-Blocked. Those crops come from only 561 images, each reused about 3× per epoch at different positions. Augmentation therefore matters, and validation must be watched for overfitting. A **class-weighted loss** for Road-Blocked is also an option for Phase 4, since Road-Clear outnumbers it about 4.4:1 in pixels.
- The test split has the same rarity (16.4% of images), so the benchmark reflects the training distribution.
- **Leakage check, train against test: 0 of 450 test IDs appear in train.** ✅ Validation was checked after its download.

**Step 2: full download (started 2026-10-14 11:26, approved).** `cv/fetch_rescuenet.sh` runs resumable curl downloads. **Size and MD5 are checked against Figshare** (train `7ab79503…`, validation `51360be8…`). Files are extracted to `data/rescuenet_train/images` and `data/rescuenet_val/{images,labels}`, the counts are checked, and the zips are deleted. The log was `data/downloads_log.txt` (not in this repository). The measured speed was about 9.3 MB/s (74 Mbps), so about 40 min in total.

**Results of steps 2–4 (2026-10-14): ✅ Phase 3 gate passed.**
- Downloads finished at 11:50, after about 25 min. **Size and MD5 were verified** for both zips. 3,595 training images, 449 validation images and 449 validation masks were extracted. The counts were correct and the zips were deleted. Disk use: 18 GB for train and 2.3 GB for validation.
- `cv/build_sampling_index.py` found **zero leakage** between train and test, validation and test, and train and validation. Every image has a mask.
- The sampling index `data/rescuenet_train/sampling_index.npz` (33 MB) covers 561 images with Road-Blocked and 2,364 with any road.
- Validation selections: `selection_val_all.csv` (449 images) and **`selection_valfast.csv` (113 images, which are all 63 validation images with Road-Blocked plus 50 others picked with a fixed seed)** for validation after each epoch.

**Known limitation (recorded, not fixed).** RescueNet's splits are random by image. Neighbouring frames from the same flight may sit in different splits, so test scores can be somewhat optimistic. This affects the baseline and our model equally, so the before and after comparison stays fair. The Brighton orthophoto, from our own data, remains the independent check.

### Phase 4: Training (settings drafted 2026-10-14, waiting for review)

Fixed by earlier decisions: **SegFormer-B2** (D12, about 27M parameters, about 110 MB fp32 or 55 MB fp16 as ONNX), **NVIDIA public weights** (D12, non-commercial terms), the **local RTX 5070 Ti** (D11), 11 RescueNet classes, and native resolution (never shrunk).

#### Settings

✱ marks settings that needed a team decision. The others are standard choices that could change on request.

| # | Setting | Proposed | Why |
|---|---|---|---|
| 1 ✱ | **Starting weights.** This picks which earlier task the starting numbers come from. All of them are fully retrained on RescueNet. | **`nvidia/segformer-b2-finetuned-cityscapes-1024-1024`** (the full model, with its 19-class output layer replaced by an 11-class one) | It already outlines roads, cars, vegetation and buildings, at our exact crop size (1024²), which is the biggest head start. Caveat: it learned from street-level views, not top-down ones. |
| | *alternative (a)* | `nvidia/mit-b2`: the ImageNet backbone only, with the decoder trained from scratch | The cleanest general start, but slower to converge |
| | *alternative (b)* | `nvidia/segformer-b2-finetuned-ade-512-512` | General scenes, but trained at 512² |
| 2 | Input and normalization | RGB 0–1, then ImageNet mean and standard deviation | Must match `export_segformer_onnx.py`, which folds this into the ONNX graph for ESP |
| 3 | Crop | 1024², cut during training from full-resolution images | Phase 3 decision |
| 4 | Crop sampling | 50% centered near a Road-Blocked pixel (with ±384 px jitter so it isn't always centered), 25% near any road pixel, 25% uniform | Uniform crops contain Road-Blocked only 6.2% of the time (Phase 3 statistics) |
| 5 | Augmentation | Horizontal and vertical flips, 90° rotations, mild brightness and contrast (±20%) and saturation (±10%), **mild scale jitter of 0.8–1.25×**, light blur on 20% of crops | Top-down images have no fixed "up". Scale jitter covers differences in altitude and GSD (for example our 2 cm orthophotos) without changing the overall scale. Blur mimics orthophoto resampling. |
| 6 ✱ | **Loss: Road-Blocked penalty multiplier** | Cross-entropy, with **Road-Blocked mistakes counting 3×** and other classes 1× | This is neither learned nor part of the model weights. It is the grading rule during training. Road-Blocked is 1.6% of pixels, so without it the model could score about 98% while largely ignoring blockages. Alternatives were 1× (none) or 5× (aggressive). |
| 7 | Optimizer | AdamW, learning rate 6e-5 (10× for the output layer), weight decay 0.01, 1-epoch warmup, then polynomial decay | SegFormer paper defaults |
| 8 | Precision and batch | bf16 mixed precision. Batch 2 with gradient accumulation 4 gives an effective batch of 8. The final batch size was set by the timing probe from peak VRAM. | Fits in 16 GB at 1024² |
| 9 | Epoch definition | 3,595 crops, one per training image on average | Epochs stay comparable whatever the sampling mix |
| 10 | **Time budget per run** | **At most 8 hours, run overnight and unattended** (team decision 2026-10-14, to keep the GPU free during the day). Epochs = budget ÷ measured epoch time, capped at 40. | The first rough estimate was about 10–20 min per epoch, so about 25–40 epochs. The timing probe replaced the estimate. Daytime GPU work was limited to the short steps 0–2 (about 40 min). |
| 11 | Validation during training | Every epoch on a fixed **val-fast** subset (all validation images with Road-Blocked plus 50 others, about 120 images, about 3 min). The full 449-image validation set runs on the best checkpoints at the end. The same 1024/256 sliding window as the pipeline. | Running full validation every epoch (about 13 min) would use up the time budget |
| 12 | Checkpoint selection | Best **validation Road-Blocked IoU**. Keep the top 3. **Stop early** after 8 epochs without improvement. | Watches for overfitting from reusing the 561 blocked images |
| 13 | Guardrails | Validation **Road-Clear** and **Vehicle** IoU must not fall more than 0.05 below the baseline's validation numbers | Blockage gains must not cost roads or vehicles |
| 14 | Data loading | 6 worker processes (9800X3D, 8 cores) decoding JPEGs | Decoding a 4000×3000 image takes about 50 ms. This keeps the GPU busy. |
| 15 | Reproducibility | Fixed seed. Each run folder `cv/runs/<run_id>/` gets config.json, a copy of the training script, a per-epoch metrics CSV, checkpoints and a log, plus one row in the experiment log. | Before and after audit trail |

**Decided on 2026-10-14.** #1, the starting weights, are **Cityscapes-1024 B2**. #6, the Road-Blocked penalty, is **3×**. #10, the budget, is at most 8 h of GPU time, run **whenever the GPU is free (overnight or in daytime gaps), with pause and resume**.

**What we are training.** The **SegFormer-B2** architecture (MiT-B2 encoder with an all-MLP decoder), starting from NVIDIA's Cityscapes checkpoint. Its 19-class output layer is replaced by an 11-class RescueNet one, and the model is then fine-tuned on the RescueNet training split. The result is **our model** (working name *ADIS SegFormer-B2*), exported to ONNX for ESP. The borrowed B3 baseline is only the comparison and is not trained further.

*ONNX note.* ONNX is the file format the finished model is saved in. It is not a source of weights. The NVIDIA weights can be downloaded freely ("open weights"), but they are under the non-commercial licence (D12).

**Pause and resume (team request, 2026-10-14).** Training runs in short GPU sessions whenever the GPU is free.
- `pause` makes the trainer finish the current step, **save a full checkpoint at once** (model, optimizer, learning-rate schedule, sampler and random state) and exit. At most a few seconds of work are lost.
- `resume` continues from that exact step. The learning-rate schedule is step-based, so pauses don't change the result.
- The 8 h budget counts **GPU training time** and not wall-clock time. Each start costs about 1 min of loading.
- `cv/train.ps1` has simple commands (`start`, `pause`, `resume`, `status`), plus a status line showing the epoch, step, best validation score and estimated time left.
- Machine check, 2026-10-14: sleep and hibernate on AC power were set to Never ✅. The team reported no automatic update restarts.

#### Order of work

0. **Baseline on validation (new, about 15 min of GPU).** Score the baseline on all 449 validation images and on the val-fast subset. This gives the reference for the gate and the guardrails. *Caveat:* we don't know whether the baseline's author trained on the validation set. If so, its validation score is inflated, which makes our gate harder to pass.
1. **Smoke test (about 5 min).** Overfit a handful of crops to confirm that the loss falls and the pipeline is wired correctly.
2. **Timing probe (about 20 min).** Run about 300 training steps and one val-fast pass. This measures seconds per step, peak VRAM, batch size and the real epoch time, which give the number of epochs that fit the budget. **Report back before the full run.**
3. **Full run** (overnight, at most 8 h, unattended). Requirements:
   - It is launched as a **detached process**, which survives closing the Claude session. It writes `train.log` and `summary.json`.
   - It **saves a checkpoint every epoch** (model, optimizer and sampler state) and **resumes automatically** from the last checkpoint if interrupted, for example by a power blip or a Windows Update restart.
   - **The PC must not sleep.** Use a keep-awake request from the app, or a "Never sleep" power plan for the night.
   - **Windows Update must not restart overnight.** Set active hours over the run, or pause updates for a day.
   - In the morning, Claude reads the log and summary and reports the results. The team then decides on export.
4. Export the best checkpoint to ONNX (fp32 and fp16), check parity and check the size (target at most 100 MB). Then go to Phase 5.

- **Gate.** Road-Blocked IoU on the validation set beats the baseline's validation IoU, with the guardrails (#13) held.

#### Progress log

- **Code (2026-10-14).** `cv/train_segformer.py` implements all the D14 settings, with train, smoke and probe modes. Crops are reproducible from (seed, epoch, sample), so a resume is exact. `cv/train.ps1` provides start, pause, resume and status as a detached process.
- **Step 0, baseline on val-fast (113 images): ✅** RB IoU **0.515** (P 0.738, R 0.630), Road-Clear 0.707, Vehicle 0.671, mIoU 0.674. Blockages found 60/83, flagged blobs real 80/123, no-blockage images flagged 7/50. Results are in `cv/benchmarks/baseline_rbh227_val_fast/`. **Guardrails for our model on val-fast: Road-Clear ≥ 0.657 and Vehicle ≥ 0.621.** The baseline scores higher on validation (0.515) than on test v1 (0.448). Either validation is easier, or the baseline's author used it, which would make our gate harder.
- **Step 0, baseline on full validation (449 images): ✅ This is the Phase 4 gate reference.** RB IoU **0.392** (P 0.509, R 0.630), Road-Clear 0.761, Vehicle 0.730, mIoU 0.678. Blockages found 60/83, flagged blobs real **80/216**, no-blockage images flagged **55/386 (14%)**, blocked called clear 10.7%. Both validation folders were frozen read-only.
  - **Finding.** Val-fast, where 63 of 113 images have blockages, hides the false-alarm problem. Across all 386 validation images with no blockage, the baseline flags 1 in 7, and 63% of its blockage blobs are false.
  - **Gate.** Our model's full-validation RB IoU must be above 0.392, with Road-Clear ≥ 0.711 and Vehicle ≥ 0.680 (guardrail −0.05). Full-validation precision is tracked as well as IoU.
- **Val-fast enlarged (team decision, 2026-10-14).** `selection_valfast.csv` now has **163 images, 63 with Road-Blocked and 100 without** (the original 50 plus 50 more, with a fixed seed). False alarms therefore weigh more in checkpoint selection. The previous 113-image list is kept as `selection_valfast_113.csv`, and the frozen `baseline_rbh227_val_fast/` results belong to it. The baseline was to be re-scored on the 163-image set after the probe.
- **Step 1, smoke test: ✅** Cityscapes B2 loaded, with only the output layer re-initialized (19 to 11 classes). The loss on 8 fixed crops fell from 1.85 to 0.07 in 150 steps.
- **Baseline on val-fast 163: ✅** RB IoU **0.496** (P 0.700, R 0.630), Road-Clear 0.732, Vehicle 0.668. Blockages found 60/83, flagged blobs real 80/132, no-blockage images flagged 13/100. Frozen in `cv/benchmarks/baseline_rbh227_val_fast163/`. **Per-epoch guardrails on val-fast 163: Road-Clear ≥ 0.682 and Vehicle ≥ 0.618.**
- **Step 2, timing probe: ✅** (`cv/runs/timing_probe/probe.json`). **0.75 s per step** (8 crops, 0.094 s per crop). **Peak VRAM 11.4 GB** of 16, so batch 2 with accumulation 4 fits. Val-fast 163 takes **2.7 min**. That is **about 8.3 min per epoch including validation, so 40 epochs take about 5.5 h of GPU time**, under the 8 h budget, and early stopping may end it sooner. This was far faster than the guess of 3–8 h per run, which was for a much smaller run. The loss fell from 2.37 to 1.45 over the first 300 steps, still in warmup. The probe's validation scores only check the wiring.
- **Run 1 `b2_cityscapes_rb3` (started 13:10).** Val-fast RB IoU for epochs 0–4 was 0.171, 0.246, 0.257, 0.263 and 0.251. Precision stayed around 0.27 and recall around 0.82, and 59–80 of 100 no-blockage images were flagged. Vehicles rose from 0 to 0.49, so they were being learned.
  - **Diagnosis.** Road-Blocked was boosted twice. Crops centered on blockages made up 50%, about 8× the real frequency, *and* the loss penalty was 3×. The model therefore over-flags. **Paused at 13:55 at epoch 5, sample 3008** (resumable) for a calibration check.
- **Calibration check** (`cv/calibration_check.py`, epoch-3 checkpoint, val-fast 163, about 10 min of GPU). Each pixel was re-decided with Road-Blocked made k× harder to win.

  | k | RB IoU | Precision | Recall | Blockages found | Real blobs | No-blockage flagged |
  |---|---|---|---|---|---|---|
  | 1 (as trained) | 0.263 | 0.277 | 0.841 | 77/83 | 103/1185 | 66/100 |
  | 3 | 0.368 | 0.451 | 0.668 | 69/83 | 152/778 | 55/100 |
  | **5** | **0.370** | 0.531 | 0.550 | 62/83 | 153/536 | 40/100 |
  | 10 | 0.315 | 0.604 | 0.396 | 44/83 | 137/335 | 22/100 |
  | 24 | 0.196 | 0.703 | 0.214 | 26/83 | 112/231 | 11/100 |
  | *baseline* | *0.496* | *0.700* | *0.630* | *60/83* | *80/132* | *13/100* |

  **Result: partly bias, mostly the learned features, or simply too early.** A threshold recovers 0.11 of IoU and cuts false flags from 66 to 40. That confirms the double boost shifted the decision. Even the best threshold reaches only 0.370, though. At the baseline's precision (0.70), recall is 0.21 against 0.63. Blobs are fragmented, with 29% real at k=5 against 61% for the baseline, and Road-Clear lags (0.59 against 0.73). Caveat: this is epoch 3 of 40, at peak learning rate, compared with a fully trained baseline.
- **Decision (team, 2026-10-14).** Resume run 1 first, instead of running a 1× pilot now. A 4-epoch pilot only shows large effects, and early rankings can flip as the learning rate decays. "Too early" was the likelier explanation. **Run 1 resumed at about 14:10 to epoch 9, followed by another calibration check.** If calibrated RB IoU rose toward the baseline (about 0.45 or more), run 1 would be kept and the over-flagging fixed with a Phase 5 threshold, with no pilot. If it stayed near 0.37, the 1× pilot would run (about 40 min).
- **Run 1, epochs 5–9 (resumed 14:19).** Val-fast RB IoU was 0.221, 0.293, 0.261, 0.280 and **0.349** (epoch 9, the best). At epoch 9, precision was 0.389, recall 0.775, Road-Clear 0.645, Vehicle 0.519, and 53/100 no-blockage images were flagged. Training loss fell from 0.629 to 0.569. **Paused at 14:55 at epoch 10, sample 8.**
- **Calibration check, epoch 9.** The best k was 3–5, giving **RB IoU 0.396** (k=3: P 0.527, R 0.615, 35/100 flagged. k=5: P 0.615, R 0.525, 26/100 flagged), with Road-Clear 0.673. Epoch 3 had reached 0.370. **The result was in the grey zone.** Raw IoU improved a lot (0.263 to 0.349), so the bias was shrinking with training. Calibrated IoU rose only 0.026 in 6 epochs, though, and stayed well below the baseline's 0.496 and below the 0.45 line for keeping run 1.
- **Pilot run 2 `b2_cityscapes_rb1` (team decision, started 15:34).** Identical to run 1 (same initialization, crops, seed and 40-epoch schedule) except for a **Road-Blocked penalty of 1×**. It was to pause after epoch 4 (about 16:15) for a calibration check. The plan was to **switch** if the best calibrated RB IoU reached about 0.42 by epoch 3–4 (run 1 at epoch 3: 0.370), and otherwise to resume run 1. `train.ps1` gained `-ExtraArgs` for new-run settings.
- **Pilot result (epochs 0–4).** Raw val-fast RB IoU was 0.224, 0.307, 0.308, **0.341** and 0.310. Run 1 at the same epochs had 0.171, 0.246, 0.257, 0.263 and 0.251. Paused at 16:14 at epoch 5, sample 8 (kept and resumable). **Calibration at epoch 3, matched:** the best was **0.363** (k=2: P 0.502, R 0.567), against **0.370** for run 1 at epoch 3.

  | Epoch 3 | Raw RB IoU | Best calibrated | No-blockage flagged (raw) |
  |---|---|---|---|
  | Run 1 (3×) | 0.263 | **0.370** (k=5) | 66/100 |
  | Pilot (1×) | 0.341 | **0.363** (k=2) | 59/100 |

  **Conclusion: the penalty only shifts the decision bias.** What the model learns stays the same. Once each run is thresholded, the two are equal, within noise. The pilot only looks better on raw scores because it is less biased. The bottleneck is training progress, and possibly the capacity of B2 against the B3 baseline. **By the agreed rule, run 1 resumed at 16:25** to finish, since it was 10 epochs further along (calibrated 0.396 at epoch 9). Over-flagging would be removed with a Road-Blocked threshold in Phase 5. The threshold can be folded into the ONNX as a logit offset, so ESP needs no extra step. **Contingency:** if run 1 finished below about 0.45 calibrated, consider more capacity (B3) or longer training before Phase 5.
- **Run 1, epochs 10–16.** Raw val-fast RB IoU was 0.377, 0.351, **0.413**, 0.305, 0.306, 0.324 and 0.412. mIoU reached **0.520** (epoch 16, the best). Vehicles were around 0.55, and training loss fell from 0.549 to 0.487. Raw RB IoU swings by ±0.1 between epochs because the decision bias drifts (recall 0.74–0.88), so it is a noisy signal for selection.
- **Selection fix (team decision, applied at 17:17 at epoch 17, sample 1672).** The run was paused, its `config.json` edited (the original is kept as `config_before_2026-10-14_patch.json`), and resumed. **Patience went from 8 to 40**, so there was no early stopping and all 40 epochs ran. **keep_best went from 3 to 10.** Early stopping and keeping the top checkpoints were both keyed on the noisy *raw* RB IoU. They could have stopped the run, or discarded checkpoints whose calibrated quality was better. **Phase 5 would calibrate the kept checkpoints and the final one, and select by the best calibrated RB IoU.** This changes D14 setting #12.
- **Run 1 finished on 2026-10-15 at 01:38, after 40 epochs and 5.34 GPU hours.** The team paused it once, from 19:38 to 00:56. Epochs 30–39 were stable, with raw val-fast RB IoU of 0.416–0.455, mIoU of 0.534–0.562 and 26–41 of 100 no-blockage images flagged. Final epochs: 37 reached 0.448. 38 reached 0.454 (P 0.518, 26/100 flagged, mIoU 0.562). **39 reached 0.455** (P 0.512, R 0.802, Road-Clear 0.672, Vehicle 0.578, 29/100 flagged). Training loss was 0.359. Kept checkpoints: epochs 24, 27, 30, 31, 32 and 35–39.
- **Phase 5 step 1 started at 01:42** (`cv/select_checkpoint.sh`). It calibrates epochs 35, 37, 38 and 39 on val-fast, picks the winner by the best calibrated RB IoU, and runs the full-validation (449) gate. Results are in `cv/runs/b2_cityscapes_rb3/selection/`.
- **Selection result (val-fast 163).** The best calibrated RB IoU per checkpoint, all at k=5, was 0.472 for epoch 35, 0.476 for epoch 37, 0.471 for epoch 38 and **0.478 for epoch 39** (P 0.611, R 0.687, 66/83 found, 20/100 flagged, Road-Clear 0.686, **Vehicle 0.573**). The baseline on val-fast had 0.496, P 0.700, R 0.630, 13/100 flagged, Road-Clear 0.732 and Vehicle 0.668. This looked close to parity.
- **Phase 4 gate on full validation (449): ❌ FAILED (2026-10-15 02:00).**

  | Full validation (449) | Ours, epoch 39, k=5 (chosen) | Ours, epoch 39, k=10 (best on full validation) | **Baseline** |
  |---|---|---|---|
  | RB IoU | 0.343 | 0.356 | **0.392** |
  | Precision / recall | 0.407 / **0.687** | 0.459 / 0.614 | **0.509** / 0.630 |
  | Blockages found | **66/83** | 61/83 | 60/83 |
  | No-blockage images flagged | 96/386 (25%) | 79/386 (20%) | **55/386 (14%)** |
  | Road-Clear (guardrail ≥ 0.711) | 0.710 ✗ | 0.721 ✓ | 0.761 |
  | Vehicle (guardrail ≥ 0.680) | 0.628 ✗ | 0.627 ✗ | 0.730 |

  **Diagnosis: false alarms on scenes with no blockage.** Full validation is 86% no-blockage images (386/449), and val-fast is 61% (100/163). Our model finds *more* blockages than the baseline. It also flags far more clean scenes (25% against 14%), which val-fast under-weighted. The root cause is the training mix. With 50% of crops centered on blockages, the model learned that blockages are common. A threshold shifts every decision the same way, so it can't fully undo *where* the model learned to see blockages (debris lots and damaged areas).
  - **Lesson.** Selection and per-epoch validation should use the natural class balance of the full validation set. A subset enriched with blockages misleads. Vehicles also fail their guardrail on full validation.
  - The baseline has no licence and can't be shipped, so improving our own model remains necessary.

#### Run 1b: rebalancing fine-tune (team decision D17, launched 2026-10-15 at about 02:15)

**Goal.** Cut false alarms on scenes with no blockage and close the vehicle gap, while keeping blockage recall.

| Setting | Run 1 | **Run 1b** | Why |
|---|---|---|---|
| Start from | NVIDIA Cityscapes B2 | **Run 1 epoch 39** (`best/epoch39_rb0.455`, SHA-256 in the summary) | Keep what it learned and refine it |
| Crop mix | 50% blockage, 25% road, 25% anywhere | **20% blockage, 20% vehicle, 20% road, 40% hard negative** | A hard negative is an image with no Road-Blocked. Half of those crops are centered on heavy building damage, the debris fields the model confuses with blocked road. |
| Measured mix (200 crops) | About 50% or more contain Road-Blocked | **19% contain Road-Blocked, 38% vehicles, 81% no Road-Blocked** | Closer to the real distribution |
| Road-Blocked penalty | 3× | **1×** | The pilot showed the penalty only adds decision bias |
| Learning rate | 6e-5 peak | **1.2e-5** (1/5), 0.5-epoch warmup, polynomial decay | Refine without overwriting |
| Epochs | 40 | **12** (no early stopping, keep the top 10) | About 2.6 h of GPU including validation |
| Per-epoch validation | val-fast 163 (61% negatives) | **Full validation, 449 images (86% negatives)** | The lesson from the gate: select on the natural class balance |
| Sampling index | `sampling_index.npz` | `sampling_index_v2.npz`, adding vehicle and hard-negative locations (`cv/build_sampling_index_v2.py`) | |

**After training (chained automatically).** Calibrate the top checkpoints on **full validation** and pick the winning checkpoint and k. That is also the Phase 4 gate number. *Caveat:* selection and the gate now use the same validation set, which is mildly optimistic. **The untouched test benchmark (v1, 60 images) remains the final, unbiased claim.**

**Success (gate).** Full-validation calibrated RB IoU **above 0.392**, Road-Clear ≥ 0.711 and Vehicle ≥ 0.680. **If the gate passes,** go to Phase 5 (ONNX export with the threshold, the test benchmark before and after, and Brighton). **If it fails,** stop and present options, with no further GPU spending without a team decision.

**Run 1b result (finished 04:39 after 12 epochs and 2.46 GPU hours, selection done 05:11): gate ❌ FAILED.** Per-epoch full-validation RB IoU, as trained, was 0.344–0.360 and flat from epoch 0. Vehicles rose from 0.61 to 0.64, and Road-Clear was about 0.73. Full-validation calibration of epochs 0, 2, 7 and 1 picked **epoch 7 at k=2, with RB IoU 0.361** (P 0.483, R 0.586, 61/83 found, 67/386 no-blockage images flagged, Road-Clear 0.731 ✓, Vehicle 0.631 ✗). Logs: `cv/runs/run1b_overnight_log.txt` and `cv/runs/b2_run1b_rebalance/selection/`.

| Full validation (449) | Run 1 best (epoch 39, k=10) | **Run 1b best (epoch 7, k=2)** | Run 1b epoch 0 at k=3 (matched false alarms) | Baseline B3 |
|---|---|---|---|---|
| RB IoU | 0.356 | **0.361** | 0.339 | **0.392** |
| Precision / recall | 0.459 / 0.614 | 0.483 / 0.586 | 0.516 / 0.497 | 0.509 / 0.630 |
| No-blockage flagged | 79/386 | 67/386 | **55/386** | 55/386 |
| Road-Clear / Vehicle | 0.721 / 0.627 | 0.731 / 0.631 | 0.734 / 0.608 | 0.761 / 0.730 |

**What run 1b fixed, and what it left.**
- ✅ **The bias is fixed.** False alarms fell from 79 to 67 of 386 at the best IoU, and the model can match the baseline's 55/386. Calibration now peaks at k=1–2, so the model is no longer over-eager. Road-Clear passes its guardrail.
- ❌ **The ability to tell blockages apart is unchanged.** At the baseline's false-alarm rate, our recall is 0.50 against 0.63. Two different recipes (run 1 and run 1b) both level off at **about 0.36** full-validation RB IoU, against the baseline's 0.39. Vehicles are still about 0.63 against 0.73.
- **Interpretation.** The remaining gap is in what the model *can* tell apart. How readily it flags is no longer the issue. The most likely remaining factors are **model capacity (B2 with 27M parameters against the B3 baseline's 64M)**, the baseline's unknown training recipe and data, or both. This made the B3 question raised earlier worth testing on evidence.
- The gap is 0.03 IoU on 449 images. Its significance was not yet tested, which needs a paired bootstrap on per-image counts.

**By the agreed rule, work stopped with no further GPU spending, and the options went to the team (morning of 2026-10-15).**

**Significance check (team decision, 2026-10-15 09:40, `cv/paired_bootstrap.py`).** A paired bootstrap over the 449 full-validation images with 10,000 resamples compared the run 1b winner (epoch 7, k=2) with the baseline. **0.361 against 0.392, a difference of −0.031, with a 95% interval of −0.062 to −0.004.** Ours was better in 1.3% of resamples, so **the gap is real and small.** Caveat: if the baseline's author trained on the validation set, its validation score is inflated. Only the untouched test set can show this, and the test set is not used for training decisions. Result: `cv/runs/b2_run1b_rebalance/selection/paired_bootstrap_vs_baseline.json`.

#### Run 2: SegFormer-B3 capacity run (team decision D18, launched 2026-10-15 09:46)

Two B2 recipes level off at about 0.36, with a real gap to the B3 baseline. The next test was **model capacity**, carrying over every lesson about the recipe. The probe (`cv/runs/b3_probe/`) measured batch 1 with accumulation 8 at **8.2 GB of VRAM** and **1.85 s per step**, about 14 min per epoch. A full validation pass takes about 13 min.

| Setting | Value | Why |
|---|---|---|
| Initialization | `nvidia/segformer-b3-finetuned-cityscapes-1024-1024` (64M parameters, same NVIDIA licence, D12) | The same size as the baseline |
| Crop mix | 30% blockage, 15% vehicle, 20% road, 35% hard negative | Between run 1 (too heavy on blockages) and run 1b (a fine-tune only), trained this way from the start |
| Penalty and learning rate | 1×, 6e-5 peak, 1-epoch warmup, polynomial decay | Lessons from the pilot and run 1b. The full learning rate, since it starts from Cityscapes. |
| Epochs and validation | 28 epochs, full validation (449) every 2nd epoch, keep the top 10, no early stopping | About 9.5 h, with a 10 h budget cap (resumable if reached) |
| After training (chained) | `cv/run_selection_chain.sh` calibrates the 4 best on full validation, picks the winner, computes per-image counts and runs a **paired bootstrap against the baseline and against run 1b** | Answers both "does size help?" and "does it beat the baseline?" |

Deployment caveat if B3 won: its ONNX would be about 257 MB fp32 or 128 MB fp16. That is over the 100 MB upload default in MCP and Viya, and its speed on ESP's 4 GB GPU would need measuring. Log: `cv/runs/b3_selection_chain_log.txt`.

**B3 result (finished 17:18 after 28 epochs and 7.51 GPU hours, selection and paired tests done 18:17): size is NOT the bottleneck.** Validated epochs (full validation, raw RB IoU): 0.190, 0.166, 0.281, 0.231, 0.242, 0.261, 0.223, 0.256, 0.300, 0.306, 0.303, 0.291, 0.325 and **0.329 (epoch 27)**. The bias swung heavily mid-run, with up to 224 of 386 clean images flagged. Calibration on full validation picked **epoch 27 at k=2, with RB IoU 0.337** (P 0.455, R 0.565, 58/83 found, 75/386 flagged, Road-Clear 0.733 ✓, **Vehicle 0.658** ✗, the best of our models but still under 0.680).

| Paired bootstrap, full validation (449), 10,000 resamples | Difference | 95% interval | Result |
|---|---|---|---|
| B3 (0.337) against the baseline (0.392) | −0.055 | [−0.099, −0.012] | Real gap |
| **B3 (0.337) against our B2 run 1b (0.361)** | −0.024 | [−0.058, +0.011] | **Not distinguishable** |

**Conclusion (D19).** A model the size of the baseline, trained with every lesson about the recipe, does **not** beat our B2. Capacity is therefore not the limit. Three recipes and two model sizes all land at about 0.34–0.36 full-validation RB IoU. The baseline's edge must come from something else. Candidates are its unknown training recipe or schedule, extra data, tricks at test time, or **having seen the validation split**, which would inflate its validation score. Only the untouched test set can tell.

**B2 run 1b (epoch 7, k=2) stays our champion.** It is smaller (27M parameters, about 55 MB fp16) and faster on ESP. B3 is kept on disk as a challenger record for Model Manager and is not deployed.

**Metrics captured for Model Manager and VA** (the contract is unchanged, with additions). Per-epoch `metrics.csv` and `confusion_epochs.jsonl` on full validation. `summary.json` adds `parent_checkpoint_sha256`, `crop_mix` and `validation_data`. Calibration JSONs for each checkpoint are in `selection/`. Lineage for Model Manager runs from NVIDIA Cityscapes B2 to run 1 (40 epochs) to run 1b (12 epochs).

- **Pause and resume test: ✅** A throwaway run was paused at sample 88, step 11, and resumed at exactly sample 88, step 11. It continued to sample 168, step 21, and paused cleanly again. The test checkpoints were deleted, and the logs are kept in `cv/runs/`.

### Phase 5: Thresholds and final evaluation

- Tune the Road-Blocked confidence bands (auto-publish, review, drop) on the **validation** split only.
- Evaluate on benchmark v0 and v1 (**test**) and on Brighton. Results go in their own folders and never overwrite the baseline.
- **Success bar, before to after.** Road-Blocked IoU and blockage recall go up, without more false controls or more blocked roads called clear. Report every metric, including any that got worse.

#### Phase 5 result: final benchmark (2026-10-17, `cv/phase5_benchmark.sh`, log `cv/benchmarks/phase5_log.txt`)

**Champion export.** `cv/export_segformer_onnx.py --threshold Road-Blocked=2 --fp16` wrote `cv/models/keylucent-b2-run1b-ep07/`, with fp32 at **110 MB** and **fp16 at 55 MB**. The fp16 file fits the 100 MB upload default. The threshold k=2 is built in as a logit offset (`export_info.json → decision_thresholds_k`).
- **Parity.** ONNX and PyTorch agree on 100% of classes. fp16 and fp32 are identical on test, with 43/53 found by both and 137 against 138 predicted blobs.
- **Fidelity check.** The fp16 ONNX on full validation reproduces the calibration exactly (RB IoU 0.361, P 0.483, R 0.588, 61/83, 67/386).

**Test v1: 60 images that no model of ours used for training, selection or tuning** (champion fp16).

| Test v1 (60) | **Champion (B2 run 1b epoch 7, k=2)** | Baseline (B3, borrowed) |
|---|---|---|
| **Blockage detection rate** | **43/53 (81%)** | 37/53 (70%) |
| Blocked scenes flagged | **37/40** | 33/40 |
| **False-alarm rate (no-blockage images)** | 9/20 (45%) | **4/20 (20%)** |
| · clear-road controls / hard negatives | 3/10 · **6/10** | 2/10 · 2/10 |
| Blocked road called *clear* (the most dangerous error) | **8.7%** | 12.5% |
| RB precision / recall | 0.713 / **0.628** | 0.701 / 0.553 |
| RB IoU (technical) | **0.501** | 0.448 |
| Road-Clear / Vehicle IoU | 0.598 / 0.564 | **0.647 / 0.683** |
| Model size | **27M parameters, 55 MB (fp16)** | 64M parameters, 257 MB |

**Paired bootstrap (60 images).** RB IoU +0.053, with a 95% interval of −0.049 to +0.165. The champion was better in 82.7% of resamples. It is **ahead, but not statistically significant**, on 60 images.

**Test v0 (16 images, for continuity).** RB IoU **0.546** against the baseline's 0.340. Blockages found **13/14** against 9/14.

**Brighton 2 cm (our own orthophoto).** **6 vehicle blobs, matching all 6 cars** (the baseline found 5 and part of a 6th). 0 false Road-Blocked. Outputs are in `odm/datasets/brighton_beach/seg_2cm_champion/`.

**Reading the results.**
- On unseen test images, the champion **catches more blockages** (81% against 70%). It also **calls fewer blocked roads clear** (8.7% against 12.5%). Its deployment size is about 2.3× smaller.
- In return, it raises **more false alarms on heavily damaged scenes** (hard negatives 6/10 against 2/10). In our design those go to the human review queue (P15) before reaching the EOC map.
- It is weaker on **vehicles and clear road**, which are secondary classes for this product.
- On validation the baseline led (0.392 against 0.361). On test the champion leads (0.501 against 0.448). This is consistent with the baseline having been tuned or trained on the validation split, but doesn't prove it.
- Limit: 60 test images is a small set. The differences show a direction and are not significant.

### Phase 6: Export, SAS registry and visuals

- Export ONNX with the same inputs and outputs as the baseline (through `export_segformer_onnx.py`). Verify parity. Target at most 100 MB.
- Register the baseline and the fine-tuned model in **SAS Model Manager**, as one project with two versions and the winner as champion. Attach metrics and comparison images. This would likely go through `sasctl` from local Python, since the MCP tools mainly list and publish. **[Open: verify ONNX registration on our tenant]**
- Load the before and after metrics into a CAS table and build a **Visual Analytics** before and after report with the MCP report tools.

**Phase 6 done (2026-10-23).** The scripts are in `sas/` and run from the project folder with `cv/.venv`.

| Step | Script | Result |
|---|---|---|
| Metrics table | `build_model_metrics.py` writes `sas/data/model_metrics.csv` (long format) and `model_files.json` (SHA-256, MB, parameters) | 80 rows: 3 models × test_v1 and val_all |
| Model Manager | `register_models.py`, then `set_champion.py` | Project **"KeyLucent - Road Blockage Segmentation"** in the Public repository. It holds the baseline, the **champion** (fp16 ONNX, labels and export_info uploaded, with a verified SHA-256 round trip) and the B3 **challenger**, with headline metrics and lineage as properties. Setting the champion flag needs project and model variables (ONNX inputs and outputs: `images` to `class_map` and `confidence`). |
| VA tables | `build_va_tables.py` writes `KL_COMPARE_TEST`, `KL_COMPARE_VAL`, `KL_TRAIN_FULLVAL`, `KL_MODEL_COMPARISON` and `KL_TRAINING_HISTORY` to CAS `Public` (in memory, and saved as `.sashdat`) | One table per view, because report controls can't be wired through the API |
| VA report | Built through SAS MCP `create_report` and `apply_report_operations` | **"KeyLucent - Model before vs after"** in My Folder, with the pages *Before vs after* (test), *Validation* (3 models) and *How it learned* (per-epoch curves). PNG backups are in `sas/exports/`. |

A finding during registration: the baseline ONNX has **64.0M parameters**, which is the size of a SegFormer-B4. It was noted as a B3 on 2026-10-14. Its labels now read "public, 64M". The comparison with our 27M model stands. The test-set false alarms are shown in full: 9/20 no-blockage images for the champion against 4/20 for the baseline, driven by the hard negatives. That is why vision detections go to the review queue (P15).

### Phase 7: ESP deployment

- Import the ONNX into the ESP project package. This is manual in ESP Studio, since the MCP has no ESP tools.
- Measure ESP throughput (tiles per second on the 4 GB GPU) to size realistic survey areas.

### Stretch: a challenger trained in SAS

- A DLPy UNet trained in CAS on a reduced crop set, compared on the same benchmark and registered as a challenger.
- Only if Phases 1–7 are on track.

## Headline metrics (team decision 2026-10-17)

For the demo, the Model Manager properties and the VA report, **operational metrics come first**. IoU stays as the technical comparison.

| Headline | Definition | Why |
|---|---|---|
| **Blockage detection rate** | Labeled blockage areas found. A blob counts as found if at least 25% of it is predicted Road-Blocked. | It answers how many real blockages are caught. Each one becomes a map point for the EOC. |
| **False-alarm rate** | The share of no-blockage images with more than 0.5% of pixels predicted Road-Blocked | It answers how often a clean scene is flagged. It drives the load on the review queue. |
| Precision and recall (pixels) | Precision is the share of flagged pixels that are truly blocked. Recall is the share of blocked pixels that are flagged. | Supporting detail |
| IoU (technical) | Overlap of the predicted and labeled outlines (∩ / ∪) | The standard comparison. It is strict about outline precision and is **not** a detection rate. |

Reminder: an IoU of 0.36 does not mean the model detects 36%. On full validation the champion finds 61/83 (73%) of labeled blockage areas, with false alarms on 67/386 (17%) of clean scenes. The baseline finds 60/83 (72%), with false alarms on 55/386 (14%).

## Metrics captured for the SAS reports (verified 2026-10-14)

| Topic | Metrics | Produced by and file | Destination |
|---|---|---|---|
| **Quality before and after** | Road-Blocked IoU, precision and recall. Blockages found. Flagged blobs real. No-blockage images falsely flagged (controls and hard negatives). Blocked called clear. Road-Clear and Vehicle IoU. mIoU. **Paired bootstrap CI** of the difference. | `evaluate_seg.py` writes `metrics.json` and `per_image.csv` (including `rb_tp/fp/fn`) | Model Manager properties and VA |
| **How it learned** | Per epoch: training loss, learning rate, val-fast IoU, precision and recall, Road-Clear and Vehicle IoU, mIoU, **false-flag rate, blockages found, blobs real**, GPU hours, minutes per epoch, GPU temperature and power | `train_segformer.py` writes `metrics.csv` | VA line charts |
| **Where errors happen** | The full 11×11 confusion matrix (label × prediction, in pixels) | `evaluate_seg.py` writes `confusion.csv` (long format). Training writes `confusion_epochs.jsonl` per epoch. | VA heat map |
| **Cost and deployability** | Parameters (B2: 27.4M), ONNX size (MB), seconds per image, provider (GPU or CPU), GPU hours to train, epochs | `summary.json` and `metrics.json → run_info`. ESP throughput in Phase 7. | Model Manager properties |
| **Provenance and governance** | Training and validation data and their licences, starting weights and their licence, every setting, the **SHA-256 of the code, config and model file**, the torch version, the GPU, dates | `config.json`, the run's copy of `train_segformer.py`, `summary.json`, `metrics.json → run_info` | Model Manager |
| **Operational impact** | Counts per 100 images for auto-publish, review and drop at the chosen thresholds | Phase 5 threshold sweep (validation only) | VA |

Note: baseline evaluation folders frozen before 2026-10-14 13:00 lack `confusion.csv` and `run_info`. Regenerate them into new folders when building the VA tables. Evaluation is deterministic, and GPU re-runs match to 0.00006.

## Safety measures for training (2026-10-14)

- Training **only reads** the data and the baseline. All writes go to `cv/runs/<run_id>/`.
- **Read-only:** all dataset images and masks (train, validation and test), the selection files, the sampling index, the baseline ONNX (8,607 files in all) and the frozen benchmark folders.
- Checkpoints are written atomically (a temporary file, then a replace). A **safety checkpoint is saved every 200 steps (about 2.5 min)**, at the end of every epoch and on pause. A crash or power cut loses at most about 2.5 min.
- The data can be downloaded again and checked against MD5. **Code and documents were under version control and backed up** (2026-10-14) in a private GitHub repository during the hackathon. It held code, documents, benchmark metrics and CSVs, run logs and configs, and small data lists. `.gitignore` excluded datasets, model files, checkpoints, ODM imagery, team planning files, local tools and environments.

## Constraints

| Constraint | Impact | Mitigation |
|---|---|---|
| Upload cap of about 100 MB (the MCP default matches the Viya default) | The 257 MB ONNX won't upload as it is | A smaller model (B2), an fp16 export, or a Viya download from a link |
| ESP GPU with 4 GB | Larger models run slower or don't fit | Prefer B2. Measure in Phase 7. |
| SAS work done by 2026-10-29 (environment deleted Oct 30). Videos due Nov 2 (`hackathon_plan.md`, not in this repository). | 18 days from Oct 13 | Gates. Stretch work only if on track. |
| Model licences | The baseline has no licence. NVIDIA SegFormer weights are for non-commercial use only. | Train our own from the NVIDIA B2 weights (accepted for non-commercial use, D12). **Retrain from a permissive base if the project goes commercial.** |

## Proposed timeline [Proposed]

| Dates | Phase |
|---|---|
| Oct 14 | 1 GPU environment · 2 benchmark v1 |
| Oct 15–16 | 3 training data |
| Oct 16–19 | 4 training (timing probe, then the full run overnight) |
| Oct 20 | 5 thresholds and final evaluation |
| Oct 21–23 | 6 export, Model Manager, VA report |
| Oct 23–25 | 7 ESP deployment |
| Oct 26–31 | Buffer, demo, stretch |

## Open questions

- [x] **P16 compute split approved** (2026-10-13)
- [x] **Model size: SegFormer-B2** (2026-10-13)
- [x] **Initialization: NVIDIA public SegFormer-B2 weights** (2026-10-13). Accepted under the non-commercial research and evaluation terms, since the project is currently non-commercial and research-oriented. **Revisit trigger:** if the model is ever used commercially, return to this step and retrain from a permissively licensed base.
- [x] ESP deployment as a manual import in ESP Studio is acceptable, so no ESP publishing destination is needed
- [ ] Hackathon rules: is there any requirement that training happens in SAS?
- [x] Model Manager accepts ONNX: **yes** (verified 2026-10-13, see below)
- [x] Visual Analytics is available: **yes** (verified 2026-10-13)

## Verification results (2026-10-13)

**Licence of the pretrained SegFormer-B2.** All public SegFormer weights (`nvidia/mit-b2` ImageNet backbone, `nvidia/segformer-b2-finetuned-ade-512-512`, `…-cityscapes-1024-1024`) are under the **NVIDIA Source Code License for SegFormer**. Under §3.3, the work *and any derivative works* may be used **"non-commercially"**, defined as **"for research or evaluation purposes only."** A model we fine-tune from them is a derivative.
- Hackathon demo: arguably fine, as non-commercial evaluation. Confirm against the hackathon rules.
- Any commercial use: not allowed. It would need a different, permissively licensed base. One example is a UNet or DeepLabV3+ (MIT-licensed `segmentation_models_pytorch`) on an Apache- or MIT-licensed ImageNet encoder, with the licence checked for each set of weights. Retraining is the other route.

**SAS Model Manager (tenant).**
- The app is served (`/SASModelManager/` returns 200). Repositories are `Public` and `DMRepository`. No models were registered before the test.
- **The ONNX test passed.** A tiny ONNX file was uploaded through the Model Repository REST API, from local Python with the user's own token. It was stored and downloaded back byte-identical, and it loads as a valid ONNX graph.
- **Custom properties are stored** (`RoadBlocked_IoU = 0.34`, `Blockages_found = 9/14`). Model Manager shows these when comparing model versions side by side.
- A test project was left in place: **"KeyLucent - MM capability test (safe to delete)"** in the Public repository.
- **Publishing destinations:** only `maslocal` (Micro Analytic Service). There is **no ESP destination**, so ESP deployment stays a manual import in ESP Studio, unless an administrator adds one.
- Upload size: the MCP's 100 MB cap doesn't apply to direct REST uploads, but Viya may enforce its own limit. B2 at fp16 (about 55 MB) avoids the question.

**SAS Visual Analytics (tenant).** The app is served (`/SASVisualAnalytics/` returns 200) and the reports service is up. Existing reports include ones created by `sas.SASVisualAnalytics`. The MCP's report tools work.

## Roles: Model Manager and Visual Analytics

| | Model Manager | Visual Analytics |
|---|---|---|
| Purpose | **The system of record for models.** Which model is which, versions, files, who and when, champion and challenger, and publishing to scoring targets. | **Presentation.** Charts and dashboards for people. |
| Holds | The ONNX files, metadata, our metrics as model properties, and attached benchmark files | A report that reads a CAS table of metrics (and later the live obstacle layer) |
| Before and after | The baseline and the fine-tuned model are registered as versions in one project. **The compare view shows their properties side by side** (IoU, recall and so on). The fine-tuned model is marked **champion**. | The visual account: bar charts of before and after, a per-image breakdown and example images |
| Computes the metrics? | No. It never computes them for externally trained models, tabular or not. Their fit statistics always come from the trainer. | No. It displays what is in the table. |

## Experiment log

| Run ID | Date | Model and initialization | Data | Epochs | Validation RB IoU | Test v0 RB IoU | Test v1 RB IoU | Notes |
|---|---|---|---|---|---|---|---|---|
| baseline_rbh227 | 2026-10-13 | SegFormer-B3, borrowed | n/a | n/a | n/a | 0.34 | not run | Frozen baseline v0 (CPU) |
| baseline_rbh227 | 2026-10-14 | SegFormer-B3, borrowed | n/a | n/a | n/a | 0.34 (GPU re-run, identical) | **0.448** [0.328–0.557] | Frozen baseline v1 (GPU) |
| b2_cityscapes_rb3 (run 1) | 2026-10-14/15 | SegFormer-B2, Cityscapes-1024 initialization, RB penalty 3× | RescueNet train | **40 (finished, 5.34 GPU h)** | val-fast calibrated 0.478 (epoch 39, k=5). **Full validation 0.343 (k=5) and 0.356 (k=10), gate ❌ (below 0.392)** | not run | not run | Finds more blockages, but with false alarms on 20–25% of clean scenes. Vehicles 0.63. |
| b2_run1b_rebalance (run 1b) | 2026-10-15 | Fine-tuned from run 1 epoch 39. 20/20/20/40 mix (hard negatives), penalty 1×, learning rate 1.2e-5 | RescueNet train | 12 (2.46 GPU h) | **Full validation 0.361 (epoch 7, k=2), gate ❌.** Against the baseline −0.031 [−0.062, −0.004] | **0.546** (13/14 found) | **0.501** against 0.448 (+0.053, not significant). Found 43/53 against 37/53. False alarms 9/20 against 4/20. | **Champion (D19).** fp16 ONNX 55 MB, with the threshold built in |
| b3_cityscapes_balanced (run 2, B3) | 2026-10-15 | SegFormer-B3 (64M), Cityscapes initialization. 30/15/20/35 mix, penalty 1×, learning rate 6e-5, validation every 2 epochs | RescueNet train | 28 (7.51 GPU h) | Full validation 0.337 (epoch 27, k=2). Against run 1b −0.024 [−0.058, +0.011] (not significant). Against the baseline −0.055. | not run | not run | Size is not the bottleneck. Vehicles 0.658. |
| b2_cityscapes_rb1 (run 2, pilot) | 2026-10-14 | Same as run 1, with RB penalty 1× | RescueNet train | 5 of 40 (paused) | val-fast best 0.341 (epoch 3). Calibrated 0.363. | n/a | n/a | Same calibrated quality as run 1, so the penalty is not the bottleneck. Kept paused. |
