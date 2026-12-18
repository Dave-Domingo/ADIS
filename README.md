# ADIS (AI Disaster Intelligence System)

ADIS uses AI to bring disaster intelligence into one place, helping relief teams decide what to do first as conditions change. This prototype starts with computer vision, turning drone photos of blocked roads into a ranked clearing order. It was built for the 2026 SAS Hackathon, where it placed second in the Public Sector track, and was tested in a simulated exercise. It is a working prototype. It has never been used in a real disaster response or tested by an emergency team.

The offline workflow runs on one Windows PC and needs no internet connection. The road network is downloaded from OpenStreetMap once, ahead of time (`network/build_network.py`). After that, scoring, consolidation, export and the clearing order all run from local files. The same steps also ran inside SAS Viya, which needs a connection. That environment was deleted after the event on October 30, 2026, so the SAS half can no longer be re-run. The code, result tables and exports remain in this repository.

![The six ADIS steps, from drone photos to a ranked clearing order](docs/figures/adis_workflow.png)

## What it does

An emergency operations center (EOC) needs to know which roads are blocked and which ones matter most. ADIS takes drone photos, finds blocked roads in them at pixel level, places each blockage on the map, merges repeat sightings into one record per obstacle, and ranks the obstacles by how much clearing each one would shorten travel from hospitals and fire stations.

A vision model finds the blockages. Fixed rules decide what happens to each one. Detections with confidence of 0.95 or higher go on the map automatically. Detections between 0.50 and 0.95 wait for a person, who can confirm, correct or reject them. Anything lower is held back. No AI model chooses the clearing order. That comes from road travel times on an OpenStreetMap network.

Every batch of detections and every reviewer decision is stored once in an append-only record ([`pipeline/ledger.py`](pipeline/ledger.py)). The map, the review list and the clearing order are rebuilt from that record.

## The six steps

| Step | What happens | Main code |
|---|---|---|
| 1. Georeference | Works out where each photo sits on the ground and how much ground each pixel covers. A full drone survey can be stitched into one map with OpenDroneMap. Single photos can be dropped into a folder. | [`odm/`](odm/), [`cv/tile_orthophoto.py`](cv/tile_orthophoto.py), [`pipeline/adis_inbox.py`](pipeline/adis_inbox.py) |
| 2. Detect | A fine-tuned SegFormer-B2 model labels every pixel as blocked road, clear road, vehicle or one of eight other classes. | [`cv/score_tiles_seg.py`](cv/score_tiles_seg.py), [`cv/train_segformer.py`](cv/train_segformer.py) |
| 3. Measure and map | Blocked pixels become outlines with a size and a map position. Outlines far from any street are set aside. | [`cv/mask_to_features.py`](cv/mask_to_features.py) |
| 4. Consolidate | Reports of the same obstacle are merged into one record with a status and a confidence. | [`pipeline/consolidate.py`](pipeline/consolidate.py), [`pipeline/ledger.py`](pipeline/ledger.py) |
| 5. Deliver | The current obstacles are written as a CSV package, with GeoJSON and shapefile copies, for any mapping tool. A QGIS project and review panel read it. | [`pipeline/export_package.py`](pipeline/export_package.py), [`gis/make_qgis_project.py`](gis/make_qgis_project.py), [`gis/qgis_review_panel.py`](gis/qgis_review_panel.py) |
| 6. Prioritize | Each obstacle's effect on travel from hospitals and fire stations is measured on the road network, and a clearing order is recommended. | [`network/offline_priority.py`](network/offline_priority.py) on the PC, [`network/network_impact.sas`](network/network_impact.sas) in SAS Viya |

The design, the data contract between steps and the decision log are in [`docs/stage_contracts.md`](docs/stage_contracts.md). The figures in [`docs/figures/`](docs/figures/) show each step.

## How it ran

This section describes how the exercise was run. It is documentation of the build. The photos, the stitched maps and the model weights are not stored in git, so the exercise can't be rebuilt exactly from this repository alone.

**On the PC (offline).** [`gis/aftermath_flights.py`](gis/aftermath_flights.py) placed held-out RescueNet photos at simulated locations in Panama City, Florida, and scored them with the trained model through steps 1 to 3. [`gis/eoc_demo.py`](gis/eoc_demo.py) ran consolidation (step 4) over those batches and the invented reports, applied reviewer decisions and wrote the package (step 5). [`pipeline/adis_inbox.py`](pipeline/adis_inbox.py) watched a folder and processed new photos dropped into it. [`network/offline_priority.py`](network/offline_priority.py) produced the clearing order (step 6). Its `--check` option compares that order with the SAS result.

**In SAS Viya.** [`sas/upload_tiles.py`](sas/upload_tiles.py) sent image tiles to a CAS table. [`sas/ADIS process batch.sas`](sas/ADIS%20process%20batch.sas) loaded the champion model from SAS Model Manager and ran the same Python scoring and consolidation code on the CAS server. [`network/network_impact.sas`](network/network_impact.sas) ranked the obstacles with `optNetwork`. [`sas/sync_ledger.py`](sas/sync_ledger.py) exchanged ledger entries between the PC and SAS. The SAS scripts read the environment address from a `SAS_VIYA_URL` environment variable.

**Recorded outputs.** The exercise results are in [`data/eoc_demo/package/`](data/eoc_demo/package/) and [`data/eoc_demo/exports/`](data/eoc_demo/exports/). The SAS ranking is in [`data/network/panama_city/net_results_sas.csv`](data/network/panama_city/net_results_sas.csv). Model evaluations are in [`cv/benchmarks/`](cv/benchmarks/), and training logs and settings for every run are in [`cv/runs/`](cv/runs/).

**Setup.** Python packages are listed in [`cv/requirements.txt`](cv/requirements.txt). The QGIS scripts run inside QGIS, and the orthophoto check needs GDAL. [`cv/fetch_rescuenet.sh`](cv/fetch_rescuenet.sh) downloads RescueNet and checks the files.

## The model

The model is SegFormer-B2, fine-tuned from NVIDIA's Cityscapes weights on 3,595 labeled RescueNet photos from Hurricane Michael (2018). Blocked road makes up about 1.6% of the labeled pixels. The training plan, every run and the reasons for each choice are in [`docs/ml_plan.md`](docs/ml_plan.md). A plain-language account is in [`docs/training_explainer.md`](docs/training_explainer.md).

It was compared against a public RescueNet SegFormer (64 million parameters), published on Hugging Face by user rbh227 (https://huggingface.co/rbh227/rescuenet-segformer), with no model card or license. Both models were scored on the same photos and the same human labels.

### Results

Source: [`sas/data/model_metrics.csv`](sas/data/model_metrics.csv), built from [`cv/benchmarks/`](cv/benchmarks/).

| | ADIS (B2, 27M parameters) | Public SegFormer (64M parameters) |
|---|---|---|
| **60 test photos** | | |
| Blockages found | 43 of 53 (81%) | 37 of 53 (70%) |
| Blockage-free photos flagged by mistake | 9 of 20 | 4 of 20 |
| Blocked-road overlap with human outlines (IoU) | 0.501 | 0.448 |
| **449 validation photos** | | |
| Blockages found | 61 of 83 (73%) | 60 of 83 (72%) |
| Blockage-free photos flagged by mistake | 67 of 386 | 55 of 386 |
| Blocked-road overlap with human outlines (IoU) | 0.361 | 0.392 |
| **Speed** (60 photos, same PC and session) | 0.74 s per photo | 1.62 s per photo |

Read the two photo sets together.

- **The 60 test photos were chosen to include many blockages.** 40 of the 60 contain blocked road, and the other 20 are 10 clear-road scenes and 10 heavily damaged scenes with no labeled blockage ([`data/rescuenet_test/selection_v1.csv`](data/rescuenet_test/selection_v1.csv), described in [`cv/benchmarks/baseline_rbh227_segformer_v1/README.txt`](cv/benchmarks/baseline_rbh227_segformer_v1/README.txt)). They are not a typical mix of scenes.
- **The test-set lead is not statistically significant.** A paired bootstrap on the 60 photos puts ADIS ahead by +0.053, with a 95% interval of -0.049 to +0.165 ([`docs/ml_plan.md`](docs/ml_plan.md), Phase 5).
- **The 449 validation photos have the dataset's typical mix**, with 386 of 449 showing no blockage. They were also used for tuning. Checkpoints and the confidence cutoff were selected on them ([`cv/runs/b2_run1b_rebalance/selection/`](cv/runs/b2_run1b_rebalance/selection/)), which gives ADIS an advantage on this set.
- **ADIS missed the target set before training.** The goal was a blocked-road overlap above the public model's 0.392 on the full validation set. ADIS reached 0.361. A paired bootstrap puts the gap at -0.031, with a 95% interval of -0.062 to -0.004 ([`docs/ml_plan.md`](docs/ml_plan.md), decisions D17 to D19 in [`docs/stage_contracts.md`](docs/stage_contracts.md)).
- **A larger model did no better.** A SegFormer-B3 (47M parameters) trained with the same recipe scored 0.337 on the full validation set. Its difference from the B2 model was not statistically distinguishable, so the smaller B2 model was kept ([`cv/runs/b3_cityscapes_balanced/`](cv/runs/b3_cityscapes_balanced/)).
- **It raises more false alarms than the public model** on both sets. Uncertain detections go to a human reviewer for this reason.
- **The speed comparison is partly due to precision.** ADIS ran at half precision (fp16) and the public model at full precision ([`cv/benchmarks/speed_same_session.csv`](cv/benchmarks/speed_same_session.csv)).

### Getting the model

The trained model is published on this repository's [Releases page](https://github.com/Dave-Domingo/ADIS/releases/tag/v1.0) as four files: the fp16 ONNX model (`segformer_1024x1024_fp16.onnx`), its labels, its export settings and its license. Download them into `cv/models/keylucent-b2-run1b-ep07/`. That folder name is the label recorded in the result files.

The model is a fine-tuned derivative of NVIDIA SegFormer-B2 and is under the NVIDIA Source Code License for SegFormer. It may be used for non-commercial research or evaluation only. See [`MODEL_LICENSE.md`](MODEL_LICENSE.md). The public comparison model is not distributed here.

## The simulated exercise

The exercise simulated the first day after a hurricane in Panama City, Florida. The damage in the photos is from Hurricane Michael. The rest of the scenario was invented.

- RescueNet photos have no GPS. Each photo was given a simulated location on a real street, and the flight times were also assigned for the exercise ([`gis/aftermath_flights.py`](gis/aftermath_flights.py), [`pipeline/tests/place_scenes.py`](pipeline/tests/place_scenes.py)).
- None of the 36 photos were used in training. They came from the test and validation sets.
- 8 of the 105 reports were invented to fill out the scenario. The other 97 came from the model ([`data/eoc_demo/package/reports.csv`](data/eoc_demo/package/reports.csv), `channel` column).
- Some photos were processed twice to simulate a second flight over the same area. A repeat sighting raises an obstacle's confidence, so this tested the merging logic. It is not evidence of accuracy, because the second pass scored the same photos.
- The reviewer decisions were also simulated.

### Exercise results

| Result | Value | Source |
|---|---|---|
| Photos | 36 | [`gis/aftermath_flights.py`](gis/aftermath_flights.py) placements, plus two survey sites |
| Reports | 105 (97 from the model, 8 invented) | [`reports.csv`](data/eoc_demo/package/reports.csv) |
| Separate obstacles after merging | 61 | [`obstacles.csv`](data/eoc_demo/package/obstacles.csv) |
| On the map | 21 (14 published automatically, 7 confirmed by the simulated reviewer) | [`obstacles.csv`](data/eoc_demo/package/obstacles.csv), `status_reason` column |
| Waiting for a reviewer | 29 | [`run_summary.json`](data/eoc_demo/exports/run_summary.json) |
| Held back for low confidence | 8 | same |
| Cleared | 3 | same |
| Size of the map CSV for the 21 obstacles | 8,088 bytes (27,117 with outlines) | [`exports/eoc_active.csv`](data/eoc_demo/exports/eoc_active.csv), [`package/eoc_active.csv`](data/eoc_demo/package/eoc_active.csv) |

Of the 21 obstacles on the map, Sherman Avenue ranked first. Clearing it saved 61.2 intersection-minutes of travel time, more than the other 20 combined at 44.4 ([`priority_offline.csv`](data/eoc_demo/package/priority_offline.csv)).

Two cross-checks ran between the PC and SAS Viya.

- On a separate set of nine obstacles, two from the model and seven invented ([`data/network/panama_city/obstacles_demo.csv`](data/network/panama_city/obstacles_demo.csv)), the PC and SAS produced the same clearing order.
- The PC and SAS rebuilt the same 61 obstacles, with the same ids, statuses and confidences, from the shared ledger ([`docs/way_ahead.md`](docs/way_ahead.md), section 5).

## Known limits

- **It was never used in a disaster or tested by an emergency team.** Locations were simulated, so map accuracy in the field was not measured.
- **The model has seen one hurricane**, from one photo collection.
- **The 0.95 auto-publish level was never tuned.** It was set as a starting point.
- **Two outlines in one photo can count as two sightings.** In the exercise, three obstacles were published automatically because one photo produced two outlines of the same blockage, which counted as a repeat sighting ([`reports.csv`](data/eoc_demo/package/reports.csv), [`obstacles.csv`](data/eoc_demo/package/obstacles.csv)).
- **The safety-critical rules were never triggered.** Consolidation treats hazards such as downed power lines as safety-critical and always sends them to a reviewer. No obstacle in the exercise was flagged as safety-critical (`safety_critical` column in [`obstacles.csv`](data/eoc_demo/package/obstacles.csv)).
- **Transmission over radio or satellite was never tested.** The CSV is small enough for a weak link by design, and sending it was not tried.
- **ArcGIS was never tested.** The exports are standard CSV, GeoJSON and shapefile formats, and they were opened in QGIS and SAS only.
- **SAS Event Stream Processing was planned and never built.** Batch processing in SAS Viya replaced it. Some working documents still describe the earlier plan, and each one carries a note saying so.
- **Test coverage** consists of scenario scripts and benchmarks. There is no full automated test suite.
- **The SAS half can't be re-run**, because the hackathon environment was deleted.

## Repository layout

| Path | Contents |
|---|---|
| `cv/` | Tiling, scoring, evaluation, training, ONNX export and timing |
| `cv/benchmarks/`, `cv/runs/` | Evaluation results and training logs (no model weights). `smoke_test`, `pause_resume_test`, `metrics_test` and `run1b_test` in `cv/runs/` are test runs. |
| `pipeline/` | Inbox, consolidation, ledger, package export and the lifecycle scenario test |
| `gis/` | Exercise setup, QGIS project and review panel |
| `network/` | Road network build, obstacle snapping, clearing order on the PC and in SAS |
| `odm/` | OpenDroneMap run script and orthophoto check |
| `sas/` | SAS Viya program, connectors, Model Manager registration, result tables and report screenshots |
| `data/` | Photo selection lists, label statistics, network tables and exercise outputs. Photos are not included. |
| `docs/` | Design and decision log, model plan, training explainer, vision notes, way ahead, figures |

The documents in `docs/` are working notes from the hackathon, lightly edited for readability, with addresses and paths removed.

## Team and credits

ADIS was built by Team KeyLucent for the 2026 SAS Hackathon, where it placed second in the Public Sector track. KeyLucent was the team's name, and it appears in some model and table labels. The team was Dave Domingo (captain), Ned Babbott and Matt Strand.

Dave directed the architecture and made the design decisions. Claude wrote the code and ran the model training under that direction.

- **RescueNet:** Rahnemoonfar, M., Chowdhury, T. and Murphy, R. (2023). RescueNet: a high resolution UAV semantic segmentation dataset for natural disaster damage assessment. *Scientific Data*. https://doi.org/10.1038/s41597-023-02799-4. The Figshare release of the dataset used here (train, validation and test sets) is under CC0.
- **OpenStreetMap:** road network and facility data © OpenStreetMap contributors, available under the Open Database License (ODbL). Road network and facility tables in `data/network/` (`nodes.csv`, `links.csv` and `facilities.csv` in `panama_city/`) are derived from OpenStreetMap and are under the ODbL 1.0. The MIT license does not cover them.
- **SegFormer:** the model starts from NVIDIA's SegFormer-B2 weights. See [`MODEL_LICENSE.md`](MODEL_LICENSE.md).

## License

The code is under the MIT license ([`LICENSE`](LICENSE)). The trained model is under the NVIDIA Source Code License for SegFormer, for non-commercial use only ([`MODEL_LICENSE.md`](MODEL_LICENSE.md)).
