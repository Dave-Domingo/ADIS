# CV model plan: training, evaluation, registry, deployment

> **Working document from the hackathon (October 2026).** It is kept as written, apart from removed addresses and paths. It records plans as they stood at the time, and some planned parts were never built. For example, scoring in SAS Event Stream Processing was planned and later replaced by a batch run. The [README](../README.md) describes the finished system.

**Status:** written 2026-10-13; phases are logged below as they run.
**Progress:** Phase 1 ✅ · Phase 2 ✅ (2026-10-14, gates passed) · Phase 3 in progress (masks + stats done; 21 GB
download running). **Phase 4 settings drafted, awaiting review.**
**SAS dependency:** Phases 1–5 are fully local. SAS (MCP, Model Manager, VA, ESP) is first needed in Phase 6.
**SAS access window:** each team gets 12 h/day. **Ours: 2 pm – 2 am local time.** Outside it the
tenant returns HTTP 502 at SAS Logon (seen 2026-10-14 morning). Schedule SAS work (Phases 6–7,
MCP checks) inside the window; local work (Phases 1–5) any time.
**Scope:** vision layer, model stage V-3 (`stage_contracts.md` §4.3). Detailed CV findings live in
`cv_recommendations.md`; this doc is the forward plan and the experiment log.

Status tags as in `stage_contracts.md`: **[Decided]**, **[Proposed]**, **[Open]**.

## Goal

Replace the borrowed baseline model with one **we trained**, show a measurable
**before/after improvement** on a frozen benchmark, and run it through SAS
(registry → ESP scoring) for the demo.

## Where we start (baseline, frozen)

| Item | Value |
|---|---|
| Baseline model | `rbh227/rescuenet-segformer` (SegFormer-B3, 64M params, no license), ONNX 257 MB |
| Frozen results | `cv/benchmarks/baseline_rbh227_segformer_2026-10-13/` |
| Benchmark v0 | 16 RescueNet **test** images (4 mixed, 8 blocked, 4 controls) |
| Road-Blocked | IoU 0.34 · precision 0.64 · recall 0.42 |
| Operational | blockages found 9/14 · flagged blobs real 12/20 · blocked scenes flagged 11/12 · controls falsely flagged 1/4 · blocked-called-clear 13.5% |
| Own-data check | Brighton 2 cm orthophoto: 5/6 cars, 0 false Road-Blocked |

## Compute split [Proposed: P16]

| Task | Where | Why |
|---|---|---|
| ODM photogrammetry | Local Docker | Already working; SAS has no Docker (`NOXCMD`) |
| Training / fine-tuning | **Local GPU** (RTX 5070 Ti 16 GB, Blackwell sm_120) | Fast, enough VRAM, training data stays local |
| Benchmark evaluations | **Local GPU** | Minutes per model |
| Model registry, versions, champion/challenger | **SAS Model Manager** | Governance + before/after record |
| Before/after visuals | **SAS Visual Analytics** report from a CAS metrics table | Model Manager's built-in charts are for tabular models, not segmentation |
| Live scoring | **SAS ESP** | Deployment target |
| Obstacle data, consolidation, network impact, review rules | **SAS CAS / networkOptimization / Intelligent Decisioning** | Per `stage_contracts.md` |
| *Stretch:* SAS-trained challenger | CAS DLPy UNet | "Trained in SAS" comparison model |

Pitch line: *we train where the GPU is; SAS governs, deploys, scores, analyzes and decides.*

### Local vs SAS training (why P16)

| | Local GPU | SAS Viya (CAS deep learning / DLPy) |
|---|---|---|
| Speed | ~3–8 h fine-tune (estimate, to be measured) | Unknown GPU; 2 CAS workers |
| Training data | Stays local | ~19 GB into Viya + CAS memory |
| Architectures | Any (SegFormer = same family as baseline) | UNet / ENet / YOLO |
| ONNX export | PyTorch (proven in this project) | DLPy `save_to_onnx` (untested for UNet) |
| SAS story | Weaker for training; strong for governance/deploy | Strongest |
| Risk (18 days left) | Low | Medium–high |

## Phases

Each phase has a **gate**: don't start the next until it passes.

### Phase 1: Local GPU environment
- Swap `cv/.venv` to CUDA PyTorch (CUDA 12.8+ build for Blackwell) and `onnxruntime-gpu`. ~3 GB download, project folder only.
- **Gate:** GPU visible to PyTorch + ONNX Runtime; baseline re-run on GPU reproduces the frozen
  benchmark v0 numbers (small float differences OK; IoU within ±0.01).
- **Result (2026-10-14): ✅ passed.**
  - Environment: `torch 2.14.1+cu130` (CUDA 13.0, `sm_120` supported) + `onnxruntime-gpu 1.31.0`; pinned in
    `cv/requirements.txt`. **torch and onnxruntime-gpu must share a CUDA major version.** The first attempt
    used torch cu128 (CUDA 12.8), and ONNX Runtime silently fell back to CPU because it is built for CUDA 13.
  - Scripts now pick the GPU via `cv/ort_util.py` (`--device auto|cuda|cpu`) and print which provider runs.
  - Speed: **80 ms per 1024² tile on GPU vs 1,978 ms on CPU (~25×)**; benchmark v0 took **36 s total
    (1.8 s/image) vs ~10 min** on CPU.
  - Reproduction: max metric difference vs frozen CPU baseline **0.00006**; blob and image-level results
    identical; 3,222 of ~192M pixels changed class (GPU rounding at boundaries). Results in
    `cv/benchmarks/phase1_gpu_check_baseline/`.

### Phase 2: Benchmark v1 (bigger, then frozen)
- Expand from 16 to ~60 RescueNet **test** images using the same selection logic
  (mixed, blocked spread light→heavy, clean controls). ~320 MB via range reads.
- Keep v0 (16) for continuity; v1 becomes the headline before/after set.
- Re-score the baseline on v1; freeze as `cv/benchmarks/baseline_..._v1/`.
- **Gate:** baseline v1 numbers frozen before any training starts.
- **Result (2026-10-14): ✅ passed.** Frozen (read-only) in `cv/benchmarks/baseline_rbh227_segformer_v1/`.
  - **60 test images** (`data/rescuenet_test/selection_v1.csv`, includes all 16 v0): 9 mixed (every mixed scene
    in the test split, so fewer than the planned 15), 31 blocked (1.0–32.5% blocked road, median 9.4%), 10 clear-road
    controls, **10 hard negatives** (new: heavy building damage, no labelled blockage, which targets the
    debris-on-lots false alarms). +44 images, 223 MB via range reads. Scored on GPU in 2 min.
  - `evaluate_seg.py` gained `--selection`, a hard-negative group in the image-level score, and per-image
    Road-Blocked pixel counts (`rb_tp/rb_fp/rb_fn`) for paired comparisons.

  | Baseline | v0 (16 img) | **v1 (60 img)** |
  |---|---|---|
  | Road-Blocked IoU | 0.340 | **0.448** (95% CI 0.328–0.557) |
  | Precision / recall | 0.639 / 0.422 | 0.701 / 0.553 |
  | Blockages found | 9/14 | 37/53 (70%) |
  | Flagged blobs real | 12/20 | 46/74 (62%) |
  | Blocked scenes flagged | 11/12 | 33/40 |
  | No-blockage images falsely flagged | 1/4 | 4/20 (controls 2/10, hard negatives 2/10) |
  | Blocked-called-clear | 13.5% | 12.5% |

  - **Why v0 and v1 differ:** v0's 16 images were harder than average by chance; 0.34 sits at the low edge of
    v1's confidence interval. This confirms the small-sample warning and is why v1 is the headline set.
  - **Consequence for the success bar:** the interval is wide (±0.11), so **judge improvement with a paired
    bootstrap on the same 60 images** (distribution of the IoU difference), not by comparing two separate numbers.

### Phase 3: Training data. **Plan below awaiting approval (2026-10-14)**

**Size check (done 2026-10-14, metadata only):**

| Split | Use | Files | Size | License |
|---|---|---|---|---|
| Train (Figshare file 40581458) | Learn weights | 3,595 images + 3,595 masks | **18.70 GB** (images 18.65 GB, masks 48.5 MB) | CC0 |
| Validation (file 40582916) | Pick best epoch, tune thresholds | 449 + 449 | **2.37 GB** | CC0 |
| Test | **Benchmark only, never trained or tuned on** | (60 already local) | n/a | CC0 |

Disk: 799 GB free on C:. Peak need ~45 GB (zips + extracted), ~21 GB after zips are deleted.

**Change from the original Phase 3 idea: no pre-cut crop set.** Pre-cutting 1024² crops was meant to
shrink the data for CAS memory and upload into Viya. With training local (D11), that reason is gone.
Better: keep the full-resolution images and **cut random 1024² crops on the fly during training**. Every
epoch then sees different crops (more variety, less overfitting) at no extra disk cost. Still **never
shrink** the images (scale must stay ~2 cm-like). What we precompute instead is a small **sampling index**
(where road and Road-Blocked pixels are in each image), so training can aim a share of crops at the
minority class.

**Steps:**
1. **Masks first (48.5 MB):** download all 3,595 training masks (one byte-range request, like the test set)
   and compute class-balance stats: images and pixel share per class, especially Road-Blocked. Tells us
   how hard to weight blocked-road crops before downloading 18.7 GB.
2. **Full downloads:** train zip (18.70 GB) + validation zip (2.37 GB), resumable (`curl -C -`). At
   100 Mbps ≈ 30 min; at 500 Mbps ≈ 6 min. Extract to `data/rescuenet_train/` and `data/rescuenet_val/`,
   verify file counts, then delete the zips.
3. **Leakage check:** confirm none of the 450 test image IDs appear in train or val.
4. **Sampling index:** per training image, the coordinates of road and Road-Blocked pixels (downsampled),
   saved as one small file (`data/rescuenet_train/sampling_index.npz`).
5. **Crop policy (proposed, final numbers set from step 1 stats):** each training crop is 1024² at native
   resolution; ~50% centred on a random Road-Blocked pixel (if the image has any), ~25% on a random road
   pixel, ~25% anywhere. Plus flips and 90° rotations (top-down imagery has no "up").
6. **Gate:** downloads verified, no test IDs in train/val, class stats + sampling index written,
   disk use recorded.

**Step 1 result: masks (done 2026-10-14).** All 3,595 training masks in `data/rescuenet_train/labels/`
(49.3 MB, one range request); per-image stats in `data/rescuenet_train/label_stats.csv`.

| Class | Share of pixels | Images containing it |
|---|---|---|
| Background | 52.5% | 94.7% |
| Tree | 22.1% | 46.8% |
| Water | 8.1% | 34.9% |
| Road-Clear | 6.9% | 55.3% |
| Buildings (4 damage levels) | 8.4% combined | 20–42% each |
| **Road-Blocked** | **1.6%** | **561 images (15.6%)**; >5%: 425; >10%: 187 |
| Vehicle | 0.3% | 37.7% |
| Pool | 0.06% | 7.3% |

- Image sizes: 4000×3000 and 4056×3040 (two camera modes), both handled by on-the-fly cropping.
- **Uniformly random 1024² crops contain any Road-Blocked only 6.2% of the time.** Without biased
  sampling the model would rarely see blockages. This confirms the 50% Road-Blocked-centred crop share.
  Since those crops come from just 561 images (each reused ~3× per epoch at different positions),
  augmentation matters and validation must be watched for overfitting. Also consider a **class-weighted
  loss** for Road-Blocked (Road-Clear outnumbers it ~4.4:1 in pixels) as a Phase 4 option.
- Same rarity as the test split (16.4% of images), so the benchmark reflects the training distribution.
- **Leakage check (train vs test): 0 of 450 test IDs appear in train.** ✅ (Validation checked after its download.)

**Step 2: full download (started 2026-10-14 11:26, approved).** `cv/fetch_rescuenet.sh`: resumable curl
downloads, **size + MD5 verified against Figshare** (train `7ab79503…`, val `51360be8…`), extracted to
`data/rescuenet_train/images` and `data/rescuenet_val/{images,labels}`, counts checked, zips deleted.
Log: `data/downloads_log.txt`. Measured ~9.3 MB/s (74 Mbps), so ~40 min total.

**Steps 2–4 result (2026-10-14): ✅ Phase 3 gate passed.**
- Downloads finished 11:50 (~25 min): **size + MD5 verified** for both zips; extracted 3,595 train images,
  449 val images + 449 val masks; counts correct; zips deleted. Disk: 18 GB train + 2.3 GB val.
- `cv/build_sampling_index.py`: **leakage 0** for train–test, val–test, train–val; every image has a mask.
- Sampling index `data/rescuenet_train/sampling_index.npz` (33 MB): 561 images with Road-Blocked, 2,364 with any road.
- Val selections: `selection_val_all.csv` (449) and **`selection_valfast.csv` (113 = all 63 val images with
  Road-Blocked + 50 fixed-seed others)** for per-epoch validation.

**Known limitation (record, don't fix):** RescueNet's splits are random by image. Neighbouring frames of
the same flight may sit in different splits, so test scores can be somewhat optimistic. This affects the
baseline and our model alike, so the before/after comparison stays fair. The Brighton orthophoto (our own
data) remains the independent check.

### Phase 4: Training. **Settings drafted 2026-10-14, awaiting review**

Fixed by earlier decisions: **SegFormer-B2** (D12; ~27M params, ~110 MB fp32 / ~55 MB fp16 ONNX),
**NVIDIA public weights** (D12, non-commercial terms), **local RTX 5070 Ti** (D11), 11 RescueNet classes,
native resolution (never shrink).

#### Settings (✱ = needs your decision; the rest are standard choices, changeable on request)

| # | Setting | Proposed | Why |
|---|---|---|---|
| 1 ✱ | **Starting weights** (which earlier task the starting numbers come from; all get fully retrained on RescueNet) | **`nvidia/segformer-b2-finetuned-cityscapes-1024-1024`** (full model; replace the 19-class output layer with an 11-class one) | Already outlines roads, cars, vegetation and buildings, at our exact crop size (1024²): the biggest head start. Caveat: street-level views, not top-down. |
| | *alt (a)* | `nvidia/mit-b2`: ImageNet backbone only, decoder from scratch | Cleanest general start; slower to converge |
| | *alt (b)* | `nvidia/segformer-b2-finetuned-ade-512-512` | General scenes, but trained at 512² |
| 2 | Input / normalization | RGB 0–1 → ImageNet mean/std | Must match `export_segformer_onnx.py`, which folds this into the ONNX graph for ESP |
| 3 | Crop | 1024², cut on the fly from full-resolution images | Phase 3 decision |
| 4 | Crop sampling | 50% centred near a Road-Blocked pixel (±384 px jitter so it's not always centred), 25% near any road pixel, 25% uniform | Uniform crops contain Road-Blocked only 6.2% of the time (Phase 3 stats) |
| 5 | Augmentation | Horizontal/vertical flips, 90° rotations; mild brightness/contrast (±20%) and saturation (±10%); **mild scale jitter 0.8–1.25×**; light blur (20% of crops) | Top-down imagery has no "up"; scale jitter covers altitude/GSD differences (e.g. our ~2 cm orthophotos) without changing the overall scale; blur mimics orthophoto resampling |
| 6 ✱ | **Loss: Road-Blocked penalty multiplier** | Cross-entropy, **Road-Blocked mistakes count 3×**, other classes 1× | *Not* learned and *not* the model weights. It's the grading rule during training: Road-Blocked is 1.6% of pixels, so without it the model can score ~98% while largely ignoring blockages. Alternatives: 1× (none) or 5× (aggressive) |
| 7 | Optimizer | AdamW, LR 6e-5 (output layer 10×), weight decay 0.01, 1-epoch warmup then polynomial decay | SegFormer paper defaults |
| 8 | Precision / batch | bf16 mixed precision; batch 2 × gradient accumulation 4 = effective 8 (final batch set by the timing probe from peak VRAM) | Fits 16 GB at 1024² |
| 9 | Epoch definition | 3,595 crops (one per training image on average) | Comparable epochs regardless of sampling mix |
| 10 | **Time budget per run** | **≤ 8 hours, run overnight, unattended** (team decision 2026-10-14: keep the GPU free during the day); epochs = budget ÷ measured epoch time, capped at 40 | My rough guess: ~10–20 min/epoch → ~25–40 epochs. The timing probe replaces the guess. Daytime GPU work limited to the short steps 0–2 (~40 min) |
| 11 | Validation during training | Every epoch on a fixed **val-fast** subset (all val images with Road-Blocked + 50 others, ~120 images, ~3 min); full 449-image val on the best checkpoints at the end. Same 1024/256 sliding window as the pipeline | Full val every epoch (~13 min) would eat the time budget |
| 12 | Checkpoint selection | Best **val Road-Blocked IoU**; keep top 3; **early stop** after 8 epochs without improvement | Watches the overfitting risk from reusing 561 blocked images |
| 13 | Guardrails | Val **Road-Clear** and **Vehicle** IoU must not drop > 0.05 below the baseline's val numbers | Don't trade roads/vehicles for blockages |
| 14 | Data loading | 6 worker processes (9800X3D, 8 cores) decoding JPEGs | 4000×3000 decode ≈ 50 ms; keeps the GPU fed |
| 15 | Reproducibility | Fixed seed; each run folder `cv/runs/<run_id>/` gets config.json, copy of the training script, per-epoch metrics CSV, checkpoints, log; one row in the Experiment log | Before/after audit trail |

**Decided 2026-10-14:** #1 starting weights = **Cityscapes-1024 B2** · #6 Road-Blocked penalty = **3×** ·
#10 budget ≤ 8 h of GPU time, run **when the GPU is free (overnight and/or daytime gaps), with pause/resume**.

**What we are training:** the **SegFormer-B2** architecture (MiT-B2 encoder + all-MLP decoder), starting from
NVIDIA's Cityscapes checkpoint, with its 19-class output layer replaced by an 11-class (RescueNet) one,
then fine-tuned on the RescueNet train split. The result is **our model** (working name *ADIS
SegFormer-B2*), exported to ONNX for ESP. The borrowed B3 baseline is only the comparison; it is not trained further.
*ONNX note:* ONNX is the file format the finished model is saved in, not a source of weights. The NVIDIA
weights are openly downloadable ("open weights") but under the non-commercial license (D12).

**Pause/resume (team request 2026-10-14):** training runs in short GPU sessions whenever the GPU is free.
- `pause` → the trainer finishes the current step, **saves a full checkpoint immediately** (model, optimizer,
  LR schedule, sampler + RNG state) and exits; loses at most a few seconds of work.
- `resume` → continues from that exact step. The LR schedule is step-based, so pauses don't change the result.
- The 8 h budget counts **GPU training time**, not wall-clock time. Each start costs ~1 min of loading.
- Simple commands in `cv/train.ps1` (`start` / `pause` / `resume` / `status`), plus a status line showing
  epoch, step, best val score and estimated time left.
- Machine check 2026-10-14: sleep and hibernate on AC = Never ✅; team reports no automatic update restarts.

#### Order of work
0. **Baseline on validation (new, ~15 min GPU):** score the baseline on all 449 val images + the val-fast
   subset. This gives the reference for the gate and guardrails. *Caveat:* we don't know whether the
   baseline's author trained on val. If they did, its val score is inflated, which makes our gate harder, not easier.
1. **Smoke test (~5 min):** overfit a handful of crops to confirm loss falls and the pipeline is wired correctly.
2. **Timing probe (~20 min):** ~300 training steps + one val-fast pass → seconds/step, peak VRAM, batch size,
   real epoch time → number of epochs that fits the budget. **Report back before the full run.**
3. **Full run** (overnight, ≤ 8 h, unattended). Requirements:
   - Launched as a **detached process** (survives closing the Claude session); writes `train.log` + `summary.json`.
   - **Checkpoint every epoch** (model + optimizer + sampler state) and **auto-resume** from the last
     checkpoint if interrupted (power blip, Windows Update restart).
   - **PC must not sleep** (keep-awake request from the app, or power plan "Never sleep" for the night).
   - **Windows Update must not restart overnight** (set active hours over the run, or pause updates for a day).
   - Morning review: Claude reads the log/summary, reports results, and the team decides on export.
4. Export best checkpoint → ONNX (fp32 + fp16), parity check, size check (target ≤ 100 MB) → Phase 5.

- **Gate:** validation-set Road-Blocked IoU beats the baseline's validation IoU, with guardrails (#13) held.

#### Progress log
- **Code (2026-10-14):** `cv/train_segformer.py` (all D14 settings; modes train/smoke/probe; crops reproducible
  from (seed, epoch, sample) so resume is exact) and `cv/train.ps1` (start/pause/resume/status, detached process).
- **Step 0, baseline on val-fast (113 images): ✅** RB IoU **0.515** (P 0.738, R 0.630), Road-Clear 0.707,
  Vehicle 0.671, mIoU 0.674; blockages found 60/83, flagged blobs real 80/123, no-blockage images flagged 7/50.
  Results: `cv/benchmarks/baseline_rbh227_val_fast/`. **Guardrails for our model on val-fast: Road-Clear ≥ 0.657,
  Vehicle ≥ 0.621.** Note: baseline scores higher on val (0.515) than on test v1 (0.448). Either val is easier,
  or the baseline's author used val, which would make our gate harder, not easier.
- **Step 0, baseline on full val (449 images): ✅ → this is the Phase 4 gate reference.**
  RB IoU **0.392** (P 0.509, R 0.630), Road-Clear 0.761, Vehicle 0.730, mIoU 0.678; blockages found 60/83,
  flagged blobs real **80/216**, no-blockage images flagged **55/386 (14%)**, blocked-called-clear 10.7%.
  Both val folders frozen read-only. **Insight:** val-fast (63 of 113 images have blockages) hides the
  false-alarm problem. Across all 386 no-blockage val images, the baseline flags 1 in 7 and 63% of its
  blockage blobs are false. **Gate:** our model's full-val RB IoU > 0.392 with Road-Clear ≥ 0.711 and
  Vehicle ≥ 0.680 (guardrail −0.05). Track full-val precision as well as IoU.
- **val-fast enlarged (team decision 2026-10-14):** `selection_valfast.csv` is now **163 images = 63 with
  Road-Blocked + 100 without** (the original 50 + 50 more, fixed seed), so false alarms weigh more in
  checkpoint selection. The previous 113-image list is kept as `selection_valfast_113.csv` (the frozen
  `baseline_rbh227_val_fast/` results belong to it). Baseline to be re-scored on the 163-image set after the probe.
- **Step 1, smoke test: ✅** Cityscapes B2 loaded; only the output layer re-initialized (19 → 11 classes).
  Loss on 8 fixed crops 1.85 → 0.07 in 150 steps.
- **Baseline on val-fast 163: ✅** RB IoU **0.496** (P 0.700, R 0.630), Road-Clear 0.732, Vehicle 0.668;
  blockages found 60/83, flagged blobs real 80/132, no-blockage images flagged 13/100.
  `cv/benchmarks/baseline_rbh227_val_fast163/` (frozen). **Per-epoch guardrails on val-fast 163:
  Road-Clear ≥ 0.682, Vehicle ≥ 0.618.**
- **Step 2, timing probe: ✅** (`cv/runs/timing_probe/probe.json`): **0.75 s/step** (8 crops; 0.094 s/crop),
  **peak VRAM 11.4 GB** of 16 (batch 2 × accumulation 4 fits), val-fast 163 = **2.7 min**,
  **≈ 8.3 min per epoch incl. validation → 40 epochs ≈ 5.5 h GPU time**, under the 8 h budget (early stop
  may end it sooner). Far faster than the 3–8 h-per-run guess for a much smaller run. Loss 2.37 → 1.45 over
  the first 300 steps (still in warmup). Probe val scores are wiring checks only.
- **Run 1 `b2_cityscapes_rb3` (started 13:10):** epochs 0–4 val-fast RB IoU 0.171 → 0.246 → 0.257 → 0.263 → 0.251;
  precision stuck ~0.27, recall ~0.82, no-blockage images flagged 59–80/100; vehicles 0 → 0.49 (learning).
  **Diagnosis:** Road-Blocked is double-boosted (50% blockage-centred crops ≈ 8× real frequency, *and* 3× loss
  penalty), so the model over-flags. **Paused 13:55 at epoch 5, sample 3008** (resumable) for a calibration check.
- **Calibration check (`cv/calibration_check.py`, epoch-3 checkpoint, val-fast 163, ~10 min GPU):**
  re-deciding with Road-Blocked made k× harder to win:

  | k | RB IoU | Precision | Recall | Blockages found | Real blobs | No-blockage flagged |
  |---|---|---|---|---|---|---|
  | 1 (as trained) | 0.263 | 0.277 | 0.841 | 77/83 | 103/1185 | 66/100 |
  | 3 | 0.368 | 0.451 | 0.668 | 69/83 | 152/778 | 55/100 |
  | **5** | **0.370** | 0.531 | 0.550 | 62/83 | 153/536 | 40/100 |
  | 10 | 0.315 | 0.604 | 0.396 | 44/83 | 137/335 | 22/100 |
  | 24 | 0.196 | 0.703 | 0.214 | 26/83 | 112/231 | 11/100 |
  | *baseline* | *0.496* | *0.700* | *0.630* | *60/83* | *80/132* | *13/100* |

  **Verdict: partly bias, mostly features (or simply too early).** A threshold recovers +0.11 IoU and cuts
  false flags 66 → 40, confirming the double boost shifted the decision. But even the best threshold reaches
  only 0.370, and at the baseline's precision (0.70) recall is 0.21 vs 0.63. Blobs are fragmented (29% real at
  k=5 vs baseline 61%), and Road-Clear lags (0.59 vs 0.73). Caveat: epoch 3 of 40, at peak learning rate,
  compared with a fully trained baseline.
- **Decision (team, 2026-10-14):** resume run 1 first rather than piloting 1× now. Rationale: a 4-epoch pilot
  only resolves large effects and early rankings can flip as the LR decays; the likelier explanation is
  "too early". **Resumed ~14:10 to epoch 9, then re-run the calibration check.** If calibrated RB IoU rises
  toward the baseline (≥ ~0.45), keep run 1 and fix over-flagging with a Phase 5 threshold (no pilot). If it stays
  ~0.37, run the 1× pilot (~40 min).
- **Run 1 epochs 5–9 (resumed 14:19):** val-fast RB IoU 0.221, 0.293, 0.261, 0.280, **0.349** (epoch 9, best);
  epoch 9 precision 0.389, recall 0.775, RC 0.645, Veh 0.519, no-blockage flagged 53/100. Train loss 0.629 → 0.569.
  **Paused 14:55 at epoch 10, sample 8.**
- **Calibration check, epoch 9:** best k = 3–5 → **RB IoU 0.396** (k=3: P 0.527 R 0.615, 35/100 flagged;
  k=5: P 0.615 R 0.525, 26/100 flagged), RC 0.673. vs epoch 3: 0.370. **Result in the grey zone:** raw IoU
  improved a lot (0.263 → 0.349, i.e. the bias is shrinking with training), but calibrated IoU only +0.026 in
  6 epochs, still well below the baseline's 0.496 and below the 0.45 "keep" line.
- **Pilot run 2 `b2_cityscapes_rb1` (team decision; started 15:34):** identical to run 1 (same init, crops, seed,
  40-epoch schedule) except **Road-Blocked penalty 1×**. Pause after epoch 4 (~16:15), then calibration check.
  **Switch** if best-calibrated RB IoU ≳ 0.42 by epoch 3–4 (run 1 epoch 3: 0.370); otherwise resume run 1.
  `train.ps1` gained `-ExtraArgs` for new-run settings.
- **Pilot result (epochs 0–4):** raw val-fast RB IoU 0.224, 0.307, 0.308, **0.341**, 0.310 (run 1 at the same
  epochs: 0.171, 0.246, 0.257, 0.263, 0.251). Paused 16:14 at epoch 5, sample 8 (kept, resumable).
  **Calibration, epoch 3 (matched):** best **0.363** (k=2: P 0.502 R 0.567) vs run 1 epoch 3 **0.370**.

  | Epoch 3 | Raw RB IoU | Best calibrated | No-blockage flagged (raw) |
  |---|---|---|---|
  | Run 1 (3×) | 0.263 | **0.370** (k=5) | 66/100 |
  | Pilot (1×) | 0.341 | **0.363** (k=2) | 59/100 |

  **Conclusion: the penalty only shifts the decision bias; it doesn't change what the model learns.** Once
  each is thresholded, the two runs are equal (difference within noise). The pilot looks better raw only
  because it is less biased. The bottleneck is training progress (and possibly B2 capacity vs the B3 baseline),
  not the penalty. **Per the agreed rule: resumed run 1 (16:25)** to finish; it is 10 epochs further along
  (calibrated 0.396 at epoch 9). Over-flagging will be removed with a Road-Blocked threshold in Phase 5 (it can
  be folded into the ONNX as a logit offset, so ESP needs no extra step). **Contingency:** if run 1 finishes below
  ~0.45 calibrated, consider capacity (B3) or longer training before Phase 5.
- **Run 1 epochs 10–16:** raw val-fast RB IoU 0.377, 0.351, **0.413**, 0.305, 0.306, 0.324, 0.412; mIoU up to
  **0.520** (ep 16, best); vehicles ~0.55; train loss 0.549 → 0.487. Raw RB IoU swings ±0.1 between epochs because
  the decision bias drifts (recall 0.74–0.88), so it's a noisy selection signal.
- **Selection fix (team decision, applied 17:17 at epoch 17, sample 1672):** paused, edited the run's
  `config.json` (original kept as `config_before_2026-10-14_patch.json`), resumed:
  **patience 8 → 40** (no early stopping; all 40 epochs) and **keep_best 3 → 10**. Reason: early stopping and top-k
  retention keyed on the noisy *raw* RB IoU could stop the run or discard checkpoints whose underlying (calibrated)
  quality is better. **Phase 5 will calibrate the kept checkpoints + the final one and select by best-calibrated
  RB IoU.** This changes D14 setting #12.
- **Run 1 finished 2026-10-15 01:38: 40 epochs, 5.34 GPU h** (paused once by the team 19:38–00:56). Epochs 30–39
  stable: raw val-fast RB IoU 0.416–0.455, mIoU 0.534–0.562, no-blockage flagged 26–41/100. Final epochs:
  37: 0.448 · 38: 0.454 (P 0.518, 26/100 flagged, mIoU 0.562) · **39: 0.455** (P 0.512, R 0.802, RC 0.672,
  Veh 0.578, 29/100 flagged). Train loss 0.359. Kept checkpoints: epochs 24, 27, 30, 31, 32, 35–39.
- **Phase 5 step 1 started 01:42** (`cv/select_checkpoint.sh`): calibrate epochs 35, 37, 38, 39 on val-fast →
  winner by best-calibrated RB IoU → full-val (449) gate run. Results in `cv/runs/b2_cityscapes_rb3/selection/`.
- **Selection result (val-fast 163):** best calibrated RB IoU per checkpoint, all at k=5: ep35 0.472, ep37 0.476,
  ep38 0.471, **ep39 0.478** (P 0.611, R 0.687, found 66/83, 20/100 flagged, RC 0.686, **Veh 0.573**).
  Baseline on val-fast: 0.496 / P 0.700 / R 0.630 / 13/100 flagged / RC 0.732 / Veh 0.668. Looked near parity.
- **Phase 4 gate on full val (449): ❌ FAILED (2026-10-15 02:00).**

  | Full val (449) | Ours ep39, k=5 (chosen) | Ours ep39, k=10 (best on full val) | **Baseline** |
  |---|---|---|---|
  | RB IoU | 0.343 | 0.356 | **0.392** |
  | Precision / recall | 0.407 / **0.687** | 0.459 / 0.614 | **0.509** / 0.630 |
  | Blockages found | **66/83** | 61/83 | 60/83 |
  | No-blockage images flagged | 96/386 (25%) | 79/386 (20%) | **55/386 (14%)** |
  | Road-Clear (guardrail ≥ 0.711) | 0.710 ✗ | 0.721 ✓ | 0.761 |
  | Vehicle (guardrail ≥ 0.680) | 0.628 ✗ | 0.627 ✗ | 0.730 |

  **Diagnosis: false alarms on no-blockage scenes.** Full val is 86% no-blockage images (386/449); val-fast is
  61% (100/163). Our model finds *more* blockages than the baseline but flags far more clean scenes (25% vs 14%),
  which val-fast under-weighted. Root cause is the training mix: 50% of crops centred on blockages taught it
  that blockages are common, and the threshold (a global shift) can't fully undo *where* it learned to see them
  (debris lots, damaged areas). Lesson: **selection and per-epoch validation should use the real class balance**
  (full val), not a blockage-enriched subset. Vehicles also fail their guardrail on full val.
  The baseline itself has no license (not shippable), so improving our own model remains necessary.

#### Run 1b: rebalancing fine-tune (team decision D17, launched 2026-10-15 ~02:15)

**Goal:** cut false alarms on no-blockage scenes and close the vehicle gap, while keeping blockage recall.

| Setting | Run 1 | **Run 1b** | Why |
|---|---|---|---|
| Start from | NVIDIA Cityscapes B2 | **Run 1 epoch 39** (`best/epoch39_rb0.455`, SHA-256 in summary) | Keep what it learned; refine |
| Crop mix | 50% blockage / 25% road / 25% any | **20% blockage / 20% vehicle / 20% road / 40% hard negative** | Hard negative = image with no Road-Blocked; half of those crops centred on heavy building damage (debris fields the model confuses for blocked road) |
| Measured mix (200 crops) | ~50%+ contain Road-Blocked | **19% contain Road-Blocked, 38% vehicles, 81% no Road-Blocked** | Closer to the real distribution |
| Road-Blocked penalty | 3× | **1×** | Pilot showed the penalty only adds decision bias |
| Learning rate | 6e-5 peak | **1.2e-5** (1/5), 0.5-epoch warmup, poly decay | Refine without overwriting |
| Epochs | 40 | **12** (no early stop, keep top 10) | ~2.6 h GPU incl. validation |
| Per-epoch validation | val-fast 163 (61% negatives) | **Full val 449 (86% negatives)** | Lesson from the gate: select on the real class balance |
| Sampling index | `sampling_index.npz` | `sampling_index_v2.npz` (+ vehicle and hard-negative locations; `cv/build_sampling_index_v2.py`) | |

**After training (chained automatically):** calibrate the top checkpoints on **full val** → winner (checkpoint + k)
→ that is also the Phase 4 gate number. *Caveat:* selection and gate now use the same val set (mildly optimistic);
the **untouched test benchmark (v1, 60 images) remains the final, unbiased claim.**
**Success (gate):** full-val calibrated RB IoU **> 0.392**, Road-Clear ≥ 0.711, Vehicle ≥ 0.680.
**If the gate passes:** proceed to Phase 5 (ONNX export with threshold, test benchmark before/after, Brighton).
**If it fails:** stop and present options (no further GPU spend without a team decision).

**Run 1b result (finished 04:39, 12 epochs, 2.46 GPU h; selection done 05:11): gate ❌ FAILED.**
Per-epoch full-val RB IoU (as trained) 0.344–0.360, flat from epoch 0; vehicles 0.61 → 0.64; Road-Clear ~0.73.
Full-val calibration of epochs 0, 2, 7, 1 → **winner epoch 7, k=2: RB IoU 0.361** (P 0.483, R 0.586, found 61/83,
no-blockage flagged 67/386, Road-Clear 0.731 ✓, Vehicle 0.631 ✗). Logs: `cv/runs/run1b_overnight_log.txt`,
`cv/runs/b2_run1b_rebalance/selection/`.

| Full val (449) | Run 1 best (ep39, k=10) | **Run 1b best (ep7, k=2)** | Run 1b ep0 at k=3 (matched false alarms) | Baseline B3 |
|---|---|---|---|---|
| RB IoU | 0.356 | **0.361** | 0.339 | **0.392** |
| Precision / recall | 0.459 / 0.614 | 0.483 / 0.586 | 0.516 / 0.497 | 0.509 / 0.630 |
| No-blockage flagged | 79/386 | 67/386 | **55/386** | 55/386 |
| Road-Clear / Vehicle | 0.721 / 0.627 | 0.731 / 0.631 | 0.734 / 0.608 | 0.761 / 0.730 |

**What run 1b fixed and what it didn't:**
- ✅ **Bias fixed:** false alarms fell (79 → 67/386 at best IoU; can match the baseline's 55/386), calibration now
  peaks at k=1–2 (the model is no longer over-eager), Road-Clear passes its guardrail.
- ❌ **Discrimination unchanged:** at the baseline's false-alarm rate, our recall is 0.50 vs 0.63. Two different
  recipes (run 1, run 1b) both plateau at **~0.36** full-val RB IoU vs the baseline's 0.39. Vehicles still ~0.63 vs 0.73.
- **Interpretation:** the remaining gap is in what the model *can* distinguish, not how eagerly it flags. The
  most likely remaining factors are **model capacity (B2 27M vs baseline B3 64M)** and/or the baseline's unknown
  training recipe/data. This is now evidence for the B3 question raised earlier (not an experiment for its own sake).
- Gap size: 0.03 IoU on 449 images. Not yet tested for significance (needs a paired bootstrap on per-image counts).

**Per the agreed rule: stopped, no further GPU spend; options presented to the team (2026-10-15 morning).**

**Significance check (team decision, 2026-10-15 09:40; `cv/paired_bootstrap.py`):** paired bootstrap over the
449 full-val images, 10,000 resamples, run 1b winner (ep7, k=2) vs baseline: **0.361 vs 0.392, difference −0.031,
95% interval [−0.062, −0.004]**; ours better in 1.3% of resamples → **the gap is real (small)**. Caveat: if the
baseline's author trained on val, its val score is inflated; only the untouched test set can tell, and the test
set is not used for training decisions. Result: `cv/runs/b2_run1b_rebalance/selection/paired_bootstrap_vs_baseline.json`.

#### Run 2: SegFormer-B3 capacity run (team decision D18, launched 2026-10-15 09:46)

Two B2 recipes plateau at ~0.36 with a real gap to the B3 baseline → test **model capacity**, carrying over
every recipe lesson. Probe (`cv/runs/b3_probe/`): batch 1 × accumulation 8 = **8.2 GB VRAM**, **1.85 s/step**
(≈ 14 min/epoch), full-val pass ≈ 13 min.

| Setting | Value | Why |
|---|---|---|
| Init | `nvidia/segformer-b3-finetuned-cityscapes-1024-1024` (64M params, same NVIDIA license, D12) | Same size as the baseline |
| Crop mix | 30% blockage / 15% vehicle / 20% road / 35% hard negative | Between run 1 (too blockage-heavy) and run 1b (fine-tune only); trained this way from the start |
| Penalty / LR | 1× / 6e-5 peak, 1-epoch warmup, poly decay | Pilot + run 1b lessons; full LR since starting from Cityscapes |
| Epochs / validation | 28, full val (449) every 2nd epoch, keep top 10, no early stop | ~9.5 h; budget cap 10 h (resumable if reached) |
| After training (chained) | `cv/run_selection_chain.sh`: calibrate 4 best on full val → winner → per-image counts → **paired bootstrap vs baseline and vs run 1b** | Answers both "does size help?" and "does it beat the baseline?" |

Deployment caveat if B3 wins: ONNX ~257 MB fp32 / ~128 MB fp16 (over the 100 MB MCP/Viya upload default; ESP
4 GB GPU speed to measure). Log: `cv/runs/b3_selection_chain_log.txt`.

**B3 result (finished 17:18, 28 epochs, 7.51 GPU h; selection + paired tests done 18:17): size is NOT the bottleneck.**
Validated epochs (full val, raw RB IoU): 0.190 → 0.166 → 0.281 → 0.231 → 0.242 → 0.261 → 0.223 → 0.256 → 0.300 →
0.306 → 0.303 → 0.291 → 0.325 → **0.329 (ep 27)**; heavy bias swings mid-run (up to 224/386 clean images flagged).
Calibration on full val: winner **epoch 27, k=2: RB IoU 0.337** (P 0.455, R 0.565, found 58/83, 75/386 flagged,
Road-Clear 0.733 ✓, **Vehicle 0.658** ✗ (best of our models, still < 0.680)).

| Paired bootstrap, full val (449), 10,000 resamples | Difference | 95% interval | Verdict |
|---|---|---|---|
| B3 (0.337) vs baseline (0.392) | −0.055 | [−0.099, −0.012] | real gap |
| **B3 (0.337) vs our B2 run 1b (0.361)** | −0.024 | [−0.058, +0.011] | **not distinguishable** |

**Conclusion (D19):** a model the baseline's size, trained with all our recipe lessons, does **not** beat our B2. So
capacity is not what limits us. Three recipes and two model sizes all land at ~0.34–0.36 full-val RB IoU. The
baseline's edge must come from something else: its unknown training recipe/schedule, extra data, test-time tricks,
or **having seen the val split** (which would inflate its val score; only the untouched test set can tell).
→ **Keep B2 run 1b (epoch 7, k=2) as our champion** (smaller: 27M params, ~55 MB fp16, faster on ESP). B3 kept on
disk as a challenger record for Model Manager; not deployed.

**Metrics captured for MM / VA (unchanged contract + additions):** per-epoch `metrics.csv` and
`confusion_epochs.jsonl` on full val; `summary.json` adds `parent_checkpoint_sha256`, `crop_mix`,
`validation_data`; calibration JSONs per checkpoint in `selection/`. Lineage for Model Manager:
NVIDIA Cityscapes B2 → run 1 (40 ep) → run 1b (12 ep).
- **Pause/resume test: ✅** throwaway run paused at sample 88 / step 11, resumed at exactly sample 88 /
  step 11, continued to sample 168 / step 21, paused cleanly again. Test checkpoints deleted; logs kept in `cv/runs/`.

### Phase 5: Thresholds + final evaluation
- Tune Road-Blocked confidence bands (auto-publish / review / drop) on the **val** split only.
- Evaluate on benchmark v0 + v1 (**test**) and Brighton. Results in their own folders, never overwriting the baseline.
- **Success bar (before → after):** Road-Blocked IoU and blockage recall up, without more false controls or
  more blocked-called-clear. Report all metrics, including any that got worse.

#### Phase 5 result: final benchmark (2026-10-17, `cv/phase5_benchmark.sh`, log `cv/benchmarks/phase5_log.txt`)

**Champion export** (`cv/export_segformer_onnx.py --threshold Road-Blocked=2 --fp16`) →
`cv/models/keylucent-b2-run1b-ep07/`: fp32 **110 MB**, **fp16 55 MB** (fits the 100 MB upload default). Threshold
k=2 baked in as a logit offset (`export_info.json → decision_thresholds_k`). Parity: ONNX vs PyTorch 100% class
agreement; fp16 vs fp32 identical on test (43/53 found both; 137 vs 138 predicted blobs).
**Fidelity check:** fp16 ONNX on full val reproduces the calibration exactly (RB IoU 0.361, P 0.483, R 0.588, 61/83, 67/386).

**Test v1: 60 images never used by any model of ours for training, selection or tuning** (champion fp16):

| Test v1 (60) | **Champion (B2 run 1b ep7, k=2)** | Baseline (B3, borrowed) |
|---|---|---|
| **Blockage detection rate** | **43/53 (81%)** | 37/53 (70%) |
| Blocked scenes flagged | **37/40** | 33/40 |
| **False-alarm rate (no-blockage images)** | 9/20 (45%) | **4/20 (20%)** |
| · clear-road controls / hard negatives | 3/10 · **6/10** | 2/10 · 2/10 |
| Blocked road called *clear* (most dangerous error) | **8.7%** | 12.5% |
| RB precision / recall | 0.713 / **0.628** | 0.701 / 0.553 |
| RB IoU (technical) | **0.501** | 0.448 |
| Road-Clear / Vehicle IoU | 0.598 / 0.564 | **0.647 / 0.683** |
| Model size | **27M params, 55 MB (fp16)** | 64M params, 257 MB |

**Paired bootstrap (60 images):** RB IoU +0.053, 95% interval [−0.049, +0.165], champion better in 82.7% of
resamples → **ahead but not statistically significant** on 60 images.
**Test v0 (16, continuity):** RB IoU **0.546** vs baseline 0.340; blockages found **13/14** vs 9/14.
**Brighton 2 cm (own orthophoto):** **6 vehicle blobs ≈ all 6 cars** (baseline: 5 + a partial 6th), 0 false
Road-Blocked; outputs in `odm/datasets/brighton_beach/seg_2cm_champion/`.

**Reading:**
- On unseen test images the champion **catches more blockages** (81% vs 70%) and **wrongly calls fewer
  blocked roads clear** (8.7% vs 12.5%), at a ~2.3× smaller deployment size.
- The trade-off is **more false alarms on heavily damaged scenes** (hard negatives 6/10 vs 2/10). In our design
  those go to the human review queue (P15), not straight onto the EOC map.
- It is weaker on **vehicles and clear road** (secondary classes for this product).
- On val the baseline led (0.392 vs 0.361); on test the champion leads (0.501 vs 0.448). This is consistent
  with (but does not prove) the baseline having been tuned or trained on the val split.
- Honest limit: 60 test images is small; differences are directional, not significant.

### Phase 6: Export + SAS registry + visuals
- Export ONNX with the same I/O as the baseline (`export_segformer_onnx.py` path); verify parity; target ≤ 100 MB.
- Register baseline and fine-tuned model in **SAS Model Manager** (one project, two versions; champion = winner).
  Attach metrics + comparison images. Likely via `sasctl` from local Python; MCP tools mainly list/publish. **[Open: verify ONNX registration on our tenant]**
- Load before/after metrics into a CAS table → **Visual Analytics** before/after report (MCP report tools).

**Phase 6 done (2026-10-23).** Scripts in `sas/` (run from the project folder with `cv/.venv`):

| Step | Script | Result |
|---|---|---|
| Metrics table | `build_model_metrics.py` → `sas/data/model_metrics.csv` (long) + `model_files.json` (SHA-256, MB, params) | 80 rows: 3 models × test_v1 / val_all |
| Model Manager | `register_models.py`, then `set_champion.py` | Project **"KeyLucent - Road Blockage Segmentation"** (Public repo): baseline, **champion** (fp16 ONNX + labels + export_info uploaded, round-trip SHA-256 verified), **challenger** B3; headline metrics + lineage as properties. Champion flag needs project + model variables (ONNX I/O `images` → `class_map`, `confidence`) |
| VA tables | `build_va_tables.py` → `KL_COMPARE_TEST`, `KL_COMPARE_VAL`, `KL_TRAIN_FULLVAL`, `KL_MODEL_COMPARISON`, `KL_TRAINING_HISTORY` in CAS `Public` (in memory + saved as `.sashdat`) | One table per view (report controls can't be wired via the API) |
| VA report | via SAS MCP `create_report` / `apply_report_operations` | **"KeyLucent - Model before vs after"** (My Folder): pages *Before vs after* (test), *Validation* (3 models), *How it learned* (per-epoch curves). PNG backups in `sas/exports/` |

Finding while registering: the baseline ONNX has **64.0M parameters** (SegFormer-B4 size), not B3 as noted on
2026-10-14; labels now say "public, 64M". "Twice its size" in the demo line still holds (64M vs 27M).
Test-set false alarms are shown honestly: champion 9/20 vs baseline 4/20 no-blockage images (hard negatives
drive it), which is why vision detections go to the review queue (P15).

### Phase 7: ESP deployment
- Import the ONNX into the ESP project package (manual in ESP Studio; no ESP tools in the MCP).
- Measure ESP throughput (tiles/s on the 4 GB GPU) to size realistic survey areas.

### Stretch: SAS-trained challenger
- DLPy UNet trained in CAS on a reduced crop set; compared on the same benchmark and registered as a challenger.
- Only if Phases 1–7 are on track.

## Headline metrics (team decision 2026-10-17)

For the demo, Model Manager properties and the VA report, **lead with operational metrics**, and keep IoU as
the technical comparison:

| Headline | Definition | Why |
|---|---|---|
| **Blockage detection rate** | Labelled blockage areas found (a blob counts as found if ≥ 25% of it is predicted Road-Blocked) | "Of real blockages, how many do we catch?" Each becomes a map point for the EOC |
| **False-alarm rate** | Share of no-blockage images with > 0.5% pixels predicted Road-Blocked | "How often do we cry wolf on a clean scene?" Drives the review-queue load |
| Precision / recall (pixels) | Of flagged pixels, share truly blocked / of blocked pixels, share flagged | Supporting detail |
| IoU (technical) | Overlap of predicted vs labelled outline (∩ / ∪) | Standard comparison; strict on outline precision, **not** a detection rate |

Reminder: IoU 0.36 ≠ "detects 36%". The champion finds 61/83 (73%) labelled blockage areas on full val,
with false alarms on 67/386 (17%) clean scenes. Baseline: 60/83 (72%), 55/386 (14%).

## Metrics captured for the SAS story (verified 2026-10-14)

| Story beat | Metrics | Produced by → file | Destination |
|---|---|---|---|
| **Before vs after quality** | Road-Blocked IoU / precision / recall; blockages found; flagged blobs real; no-blockage images falsely flagged (controls vs hard negatives); blocked-called-clear; Road-Clear / Vehicle IoU; mIoU; **paired bootstrap CI** of the difference | `evaluate_seg.py` → `metrics.json`, `per_image.csv` (incl. `rb_tp/fp/fn`) | MM model properties + VA |
| **How it learned** | Per epoch: train loss, learning rate, val-fast IoU / precision / recall, Road-Clear / Vehicle IoU, mIoU, **false-flag rate, blockages found, blobs real**, GPU hours, epoch minutes, GPU temp/power | `train_segformer.py` → `metrics.csv` | VA line charts |
| **Where errors happen** | Full 11×11 confusion matrix (label × prediction, pixels) | `evaluate_seg.py` → `confusion.csv` (long format); training → `confusion_epochs.jsonl` per epoch | VA heat map |
| **Cost & deployability** | Parameters (B2: 27.4M), ONNX size (MB), seconds per image, provider (GPU/CPU), GPU hours to train, epochs | `summary.json`, `metrics.json → run_info`; ESP throughput in Phase 7 | MM properties |
| **Provenance / governance** | Training + validation data and licenses, starting weights + license, every setting, **SHA-256 of code, config and model file**, torch version, GPU, dates | `config.json`, run copy of `train_segformer.py`, `summary.json`, `metrics.json → run_info` | MM |
| **Operational impact** | Auto-publish / review / drop counts per 100 images at chosen thresholds | Phase 5 threshold sweep (val only) | VA |

Note: baseline evaluation folders frozen before 2026-10-14 13:00 lack `confusion.csv` / `run_info`. Regenerate
them into new folders when building the VA tables (evaluation is deterministic; GPU re-runs match to 0.00006).

## Safety measures for training (2026-10-14)

- Training **only reads** data and the baseline; all writes go to `cv/runs/<run_id>/`.
- **Read-only:** all dataset images/masks (train/val/test), selection files, sampling index, baseline ONNX
  (8,607 files) and the frozen benchmark folders.
- Checkpoints written atomically (temp file + replace); **safety checkpoint every 200 steps (~2.5 min)**
  plus every epoch end and on pause, so a crash or power cut loses at most ~2.5 min.
- Data is re-downloadable and MD5-verifiable. **Code + docs are version-controlled and backed up** (2026-10-14)
  in a private GitHub repo during the hackathon. Contents: code, docs, benchmark metrics/CSVs, run logs/configs,
  small data lists. Excluded via `.gitignore`: datasets, model files, checkpoints, ODM imagery, team planning files,
  local tools/envs.

## Constraints

| Constraint | Impact | Mitigation |
|---|---|---|
| Upload cap ~100 MB (MCP default = Viya default) | 257 MB ONNX won't upload as-is | Smaller model (B2), fp16 export, or Viya downloads from a link |
| ESP GPU 4 GB | Larger models run slower or don't fit | Prefer B2; measure in Phase 7 |
| SAS work done by 2026-10-29 (environment deleted Oct 30); videos due Nov 2 (`hackathon_plan.md`) | 18 days from Oct 13 | Gates; stretch only if on track |
| Model licenses | Baseline unlicensed; NVIDIA SegFormer weights non-commercial only | Train our own from NVIDIA B2 weights (accepted for non-commercial use, D12); **retrain from a permissive base if the project goes commercial** |

## Proposed timeline [Proposed]

| Dates | Phase |
|---|---|
| Oct 14 | 1 GPU env · 2 benchmark v1 |
| Oct 15–16 | 3 training data |
| Oct 16–19 | 4 training (timing probe, then full run overnight) |
| Oct 20 | 5 thresholds + final evaluation |
| Oct 21–23 | 6 export, Model Manager, VA report |
| Oct 23–25 | 7 ESP deployment |
| Oct 26–31 | Buffer, demo, stretch |

## Open questions

- [x] **P16 compute split approved** (2026-10-13)
- [x] **Model size: SegFormer-B2** (2026-10-13)
- [x] **Initialization: NVIDIA public SegFormer-B2 weights** (2026-10-13). Accepted under the non-commercial,
  research/evaluation terms, since the project is currently non-commercial and research-oriented.
  **Revisit trigger:** if the model is ever used commercially, return to this step and retrain from a permissively licensed base.
- [x] ESP deployment as a manual import in ESP Studio is acceptable (no ESP publishing destination needed)
- [ ] Hackathon rules: any requirement that training happens in SAS?
- [x] Model Manager accepts ONNX: **yes** (verified 2026-10-13, see below)
- [x] Visual Analytics available: **yes** (verified 2026-10-13)

## Verification results (2026-10-13)

**Pretrained SegFormer-B2 license.** All public SegFormer weights (`nvidia/mit-b2` ImageNet backbone,
`nvidia/segformer-b2-finetuned-ade-512-512`, `…-cityscapes-1024-1024`) are under the
**NVIDIA Source Code License for SegFormer**, §3.3: the work *and any derivative works* may be used
**"non-commercially"**, defined as **"for research or evaluation purposes only."** A model we
fine-tune from them is a derivative.
- Hackathon demo: arguably fine (non-commercial evaluation). Confirm against hackathon rules.
- Any commercial use: not usable. Would need a different, permissively
  licensed base, e.g. a UNet/DeepLabV3+ (MIT-licensed `segmentation_models_pytorch`) on an
  Apache/MIT-licensed ImageNet encoder (license checked per weight), or retraining.

**SAS Model Manager (tenant).**
- App served (`/SASModelManager/` 200); repositories `Public` and `DMRepository`; 0 models registered before the test.
- **ONNX test passed:** a tiny ONNX file uploaded via the Model Repository REST API (local Python,
  user's own token) was stored and downloaded back byte-identical, and it loads as a valid ONNX graph.
- **Custom properties stored** (`RoadBlocked_IoU = 0.34`, `Blockages_found = 9/14`). These are
  what Model Manager shows when comparing model versions side by side.
- Test project left in place: **"KeyLucent - MM capability test (safe to delete)"** (Public repository).
- **Publishing destinations:** only `maslocal` (Micro Analytic Service). **No ESP destination**, so
  ESP deployment stays a manual import in ESP Studio (unless an admin adds one).
- Upload size: the MCP's 100 MB cap doesn't apply to direct REST uploads, but Viya may enforce its own limit. B2 at fp16 (~55 MB) avoids the question.

**SAS Visual Analytics (tenant).** App served (`/SASVisualAnalytics/` 200); reports service up;
existing reports include ones created by `sas.SASVisualAnalytics`. The MCP's report tools work.

## Roles: Model Manager vs Visual Analytics

| | Model Manager | Visual Analytics |
|---|---|---|
| Purpose | **System of record for models**: which model is which, versions, files, who/when, champion vs challenger, publishing to scoring targets | **Presentation**: charts and dashboards for people |
| Holds | The ONNX files, metadata, our metrics as model properties, attached benchmark files | A report reading a CAS table of metrics (plus, later, the live obstacle layer) |
| Before/after | Baseline and fine-tuned registered as versions in one project; **compare view shows their properties side by side** (IoU, recall, …); fine-tuned marked **champion** | The visual story: bar charts of before vs after, per-image breakdown, example images |
| Computes the metrics? | No (it never computes for externally trained models, tabular or not; their fit statistics are always supplied by the trainer) | No; displays what's in the table |

## Experiment log

| Run ID | Date | Model / init | Data | Epochs | Val RB IoU | Test v0 RB IoU | Test v1 RB IoU | Notes |
|---|---|---|---|---|---|---|---|---|
| baseline_rbh227 | 2026-10-13 | SegFormer-B3, borrowed | n/a | n/a | n/a | 0.34 | not run | Frozen baseline v0 (CPU) |
| baseline_rbh227 | 2026-10-14 | SegFormer-B3, borrowed | n/a | n/a | n/a | 0.34 (GPU re-run, identical) | **0.448** [0.328–0.557] | Frozen baseline v1 (GPU) |
| b2_cityscapes_rb3 (run 1) | 2026-10-14/15 | SegFormer-B2, Cityscapes-1024 init, RB penalty 3× | RescueNet train | **40 (finished, 5.34 GPU h)** | val-fast calibrated 0.478 (ep 39, k=5); **full val 0.343 (k=5) / 0.356 (k=10) → gate ❌ (< 0.392)** | not run | not run | Finds more blockages but 20–25% false alarms on clean scenes; vehicles 0.63 |
| b2_run1b_rebalance (run 1b) | 2026-10-15 | Run 1 ep 39 → fine-tune; 20/20/20/40 mix (hard negatives), penalty 1×, LR 1.2e-5 | RescueNet train | 12 (2.46 GPU h) | **full val 0.361 (ep7, k=2) → gate ❌**; vs baseline −0.031 [−0.062, −0.004] | **0.546** (13/14 found) | **0.501** vs 0.448 (+0.053, n.s.); found 43/53 vs 37/53; false alarms 9/20 vs 4/20 | **Champion (D19).** fp16 ONNX 55 MB, threshold baked in |
| b3_cityscapes_balanced (run 2, B3) | 2026-10-15 | SegFormer-B3 (64M), Cityscapes init; 30/15/20/35 mix, penalty 1×, LR 6e-5, val every 2 | RescueNet train | 28 (7.51 GPU h) | full val 0.337 (ep27, k=2); vs run 1b −0.024 [−0.058, +0.011] (n.s.); vs baseline −0.055 | not run | not run | Size not the bottleneck; vehicles 0.658 |
| b2_cityscapes_rb1 (run 2, pilot) | 2026-10-14 | Same, RB penalty 1× | RescueNet train | 5 of 40 (paused) | val-fast best 0.341 (ep 3); calibrated 0.363 | — | — | Same calibrated quality as run 1 → penalty not the bottleneck; kept paused |
