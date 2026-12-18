# ADIS system design and stage contracts

> **Working document from the hackathon (October 2026).** Addresses and paths were removed, and the wording was edited for readability after the event. Facts, numbers and decisions are unchanged. It records plans as they stood at the time, and some planned parts were never built. For example, scoring in SAS Event Stream Processing was planned and later replaced by a batch run. The [README](../README.md) describes the finished system.

**Role of this document.** It gives the system-wide view that ties the parts together. Details for each layer or step live in their own documents (see the document map). This document should stay true for every layer. If a layer document contradicts it, this one wins until the decision log says otherwise.

**Status tags.**
- **[Decided]** agreed by the team.
- **[Proposed]** recommended and waiting for a team decision.
- **[Open]** an unresolved question.
- **[Way ahead]** designed into the shared formats but not built for the hackathon.

## Scope [Decided, D9]

**Build the drone lane, end to end.** Drone photos go through photogrammetry, computer vision, pixel-to-map conversion, consolidation and network impact, and end as ArcGIS output.

**Design for the other contact layers without building them.** These are language, voice, structured feeds and other imagery such as satellite or traffic cameras. They are accounted for only where they affect the shared formats:
- `channel` values, and fields in the report record (§2.1) that only they populate
- obstacle types and causes that only they can produce (§2.3)
- consolidation rules that assume several channels (§3)

Their implementation stays at the way-ahead level (§4.4). **Stretch goal:** if the drone lane is finished early, pick up the next layer from §4.4.

| Area | Hackathon build | Way ahead |
|---|---|---|
| Contact layers | Drone imagery via ODM orthophotos | Language, voice, structured feeds, satellite and traffic cameras |
| Report record | Populated by vision only | All channels |
| Consolidation | Merge repeat drone detections. Clear through negative evidence on re-flights and through reviewer action. | Cross-channel corroboration, geocoding, source reliability |
| Obstacle types | Types with a vision source (§2.3) | Types only other layers can produce |
| Output | V2 snapshot (minimum). V1 live feed (target). | n/a |

## Document map

| Document | Scope |
|---|---|
| `docs/stage_contracts.md` (this one) | Workflows, unified records, lifecycle, contact layers, platform tracker, decision log |
| `docs/cv_recommendations.md` | Vision layer: tiling, ONNX and ESP, model and training, Brighton smoke test |
| `docs/ml_plan.md` | Plan for training our own model: compute split, phases with gates, SAS registry, VA and ESP, experiment log |
| `docs/status.md` (not in this repository) | Current state, backlog and pending decisions during the hackathon |
| `docs/hackathon_plan.md` (not in this repository) | Hackathon dates, video requirements, judging criteria and evidence, schedule to submission |
| `odm/README.md` | Photogrammetry step and the GeoTIFF output contract |
| *(not planned)* other layer documents | Only if the stretch goal is reached. Until then, §4.4 covers them. |

## Method: work backwards [Decided]

1. **Write down the workflows** (V1 persistent and V2 snapshot). See §1.
2. **Standardize what the end users need**, which is the obstacle overlay and the network analysis. See §2.
3. **Work out what each contact layer must convert to**, which is the report record. See §4.
4. **Build and validate the drone lane** (§4.3). Other layers stay at the way-ahead level (§4.4) unless time allows.

Each step produces a written contract, and the next step is checked against it.

---

## 1. Workflows

### Shared core (both versions) [Proposed]

```
Contact layers ─► Extract ─► Report records ─► Consolidate ─► Obstacle records ─► Review ─► Network impact ─► Output
 (§4)                         (§4.2)            (§3)           (§2.1)              (§3.3)    (§2.2)            (V1/V2)
```

- **Contact layers produce reports.** Consolidation turns reports into obstacles. One obstacle can be supported by many reports, for example radio, email and drone. [Proposed]
- **Consolidation** geocodes each report, matches it to existing obstacles (merging or creating), recomputes confidence and applies the lifecycle rules. Snapping to roads happens in the network step (see the §2.1 audit). *Hackathon build:* vision reports are already georeferenced, so geocoding is skipped. Matching merges repeat drone detections of the same obstacle.
- **Network impact comes after consolidation** and works with any solver. Options are ArcGIS Network Analyst, QGIS (built-in tools, pgRouting or GRASS), networkx, or SAS network procedures. The inputs and output fields are the same for all of them. [Decided]
- **Network impact feeds back into review.** `priority_score` also orders the human review queue, so the highest-impact items are reviewed first. [Proposed]

### V1: persistent live feed hosted in ArcGIS (ideal)

```
Ingest services (always on) ─► core pipeline ─► consolidated obstacle store
   ─► ArcGIS hosted feature layer (upsert by obstacle_id) ─► EOC map / dashboard
   ◄─ reviewer + field-crew status updates (verify / clear)
```

- It runs **for each incoming report** (event-driven), plus a **scheduled sweep** for expiry and network-impact recomputation. [Proposed]
- It publishes **upserts keyed on `obstacle_id`** through the ArcGIS API for Python. Records are updated in place and never appended again. [Proposed]
- The EOC never handles files. The layer itself is the product.
- **Platform-exclusive.** It needs a hosted feature layer and dashboard (ArcGIS Online or Enterprise).

### V2: snapshot export without a server

```
Batch of reports + previous obstacle table ─► core pipeline ─► obstacles export (CSV + spatial file)
   ─► human imports into ArcGIS / QGIS
```

- **It still needs state between runs.** Without the previous run's obstacle table as input, every run starts empty, and nothing can ever be marked cleared or merged. The exported table is the state, and the next run reads it back. [Proposed]
- It runs on demand or on a schedule, with no server.
- **Format caveat.** Shapefiles can't hold list fields, limit field names to 10 characters and store dates without times. The proposed exports are a **CSV with WGS84 lat/lon** (imported with XY Table To Point) **plus GeoJSON or a file geodatabase**. A shapefile is added only if required. In that case lists are flattened to `;`-delimited text and timestamps are stored as ISO 8601 text. [Proposed]

### How V1 and V2 differ

| Concern | V1 persistent | V2 snapshot |
|---|---|---|
| Trigger | Event-driven, plus a scheduled sweep | Manual or scheduled batch |
| State | Obstacle store (database or hosted layer) | Previous export file, read back in |
| Output | Live hosted feature layer | CSV with GeoJSON or FGDB (shapefile optional) |
| Clearing and expiry | Continuous | Applied at each run |
| Review | Queue in an app or dashboard | Rows flagged `pending_review` in the export |
| Network impact | ArcPy Network Analyst (or any solver) | QGIS, networkx or SAS (or ArcPy if available) |
| Hard dependency | ArcGIS Online or Enterprise | None |

---

## 2. End-state requirements

### 2.1 Obstacle record, audited v0.2 [Proposed]

An audit on 2026-10-13 checked each field from v0.1 against three questions. Who can populate it? Does any user of the data need it? Can it be derived instead of stored? Smoke tests were expected to revise it further.

**Design changes from v0.1.**
- **Reports move to a related table** (one obstacle to many reports), joined on `obstacle_id`. This removes every list field from the obstacle record. The same schema then works in an ArcGIS hosted layer (as a related table), a file geodatabase, a CSV, or even a shapefile. [Proposed]
- **`review_state` is merged into `status`.** The two duplicated each other, because `pending_review` and `rejected` already exist in the lifecycle. [Proposed]
- **`type` is split into `type` and `cause`.** Imagery can often see that a road is blocked without seeing *why*. Language reports can fill in the cause later. [Proposed]
- **`road_segment_id` and `snap_distance_m` become network-step outputs.** ArcGIS Network Analyst snaps point barriers within a search tolerance and reports `DistanceToNetworkInMeters`. osmnx and networkx snap to the nearest edge. Both snap points themselves, so the obstacle record doesn't need to. [Proposed]
- **`direction` is deferred and defaults to both.** No contact layer can produce it reliably. If added later, it maps to ArcGIS `CurbApproach` (0 = both directions). [Proposed]

*Scope note.* The "Language" entries below describe how way-ahead layers would populate a field. They are kept so the schema doesn't change when those layers arrive. The hackathon build populates every field from vision only.

#### Core stored fields (MVP: 11 fields plus geometry)

| Field | Type | Populated by | Feasibility | Needed by |
|---|---|---|---|---|
| `obstacle_id` | string (UUID) | Consolidation | Trivial | All (V1 upsert key, report join) |
| `type` | enum (§2.3) | Extraction, then consolidation | Vision: coarse. Language: good | Map symbols, network, TTL lookup |
| `cause` | enum (§2.3), including `unknown` | Any layer, refined over time | Vision: often `unknown` | Map popup, review, safety flag |
| `passability` | enum: blocked, partial, passable, unknown | Type default, overridden by reports | Medium. Defaults by type are feasible. Telling partial from blocked exactly is hard. | **Network** (it can't run without this field) |
| geometry | point, WGS84 (EPSG:4326) | Vision: centroid of the georeferenced box or mask. Language: geocoder | Vision: high. Language: medium | Map, network |
| `location_uncertainty_m` | float | Vision: raster georeferencing error, constant per orthophoto, a few meters without ground control points. Language: from the geocode match level (address about 10 m, street about 100 m, place about 500 m) | Medium (heuristic) | Duplicate merging, review |
| `status` | enum (§3.1, including `pending_review` and `rejected`) | Lifecycle rules and reviewers | Trivial once the rules exist | Map filter, network filter, review |
| `confidence` | float 0–1 | Consolidation formula (§3.2) | Medium. Start simple and tune with smoke tests. | Auto-publish or review |
| `first_observed_at` | datetime UTC | Vision: image EXIF capture time. Language: the stated time, else `reported_at` | Vision: high. Language: low | Lifecycle, audit |
| `last_confirmed_at` | datetime UTC | Latest supporting report | Trivial | Expiry |
| `updated_at` | datetime UTC | System (ArcGIS editor tracking can automate it in V1) | Trivial | Sync, audit |

#### Derived fields (computed, never entered by hand)

| Field | Derived from | Notes |
|---|---|---|
| `corroboration_count` | Count of distinct channels in the related reports | Stored for convenience in maps and exports |
| `source_channels` | Related reports, flattened to text such as `vision;voice` | Text, not a list |
| `safety_critical` | Lookup on `type` and `cause` | For example, `power_line_down` gives true |
| `expires_at` | `last_confirmed_at` plus the type's TTL | Makes expiry visible and auditable |
| `network_cost_factor` | Lookup on `passability` | For example, partial adds or scales cost. Tunable. |
| `description` | Template from type, cause and channels | For example "Road blocked (cause unknown), drone + radio, conf 0.84" |

#### Network-step outputs (null until network impact runs)

`road_segment_id`, `snap_distance_m`, `priority_score`, `impact_summary`, and optionally `impact_added_minutes`, `impact_population_cut_off` and `impact_facilities_unreachable`.

#### Related table: reports (one row per incoming report)

`report_id`, `obstacle_id` (null until matched), `channel` (vision, language, voice or structured), `source_id`, `received_at`, `observed_at`, `type_guess`, `cause_guess`, `passability_guess`, geometry with `location_uncertainty_m` (or `place_text` if not yet geocoded), `extraction_confidence`, `evidence_ref`, `model_or_parser_version`.

*This is the draft of §4.2, the contract every contact layer converts to.*

### 2.2 Network impact inputs and outputs [Proposed]

**How obstacles become barriers, for any solver.**

| Obstacle | ArcGIS Network Analyst | QGIS or networkx |
|---|---|---|
| Included if `status` ∈ {active, verified} | Load as point barriers | Filter rows |
| `passability = blocked` | `BarrierType` = Restriction (0) | Remove the nearest edge |
| `passability = partial` | Point: Added Cost (2) through `Attr_[Cost]`. Line or polygon: Scaled Cost (1) | Multiply the edge weight by `network_cost_factor` |
| Location | Snaps within the search tolerance and outputs `DistanceToNetworkInMeters` | Nearest edge (osmnx) |
| Direction | `CurbApproach` = 0 (either side) by default | Both edge directions |

Support for `Attr_[Cost]` varies by ArcGIS solver (route, closest facility, OD cost matrix), so it needs checking for the solver used. [Open]

**Reference data that doesn't come from contact layers and must be sourced separately.** [Open]
- A road network with travel cost (OSM via osmnx, county centerlines, or an ArcGIS network dataset)
- Critical facilities: hospitals, fire and EMS stations, shelters, the EOC
- Demand: population (census blocks) or key destinations

**Method.** Solve the baseline. Apply barriers one obstacle at a time, re-solve and take the difference. Write the network-step outputs listed above.

#### Implementation in SAS (2026-10-23) [Proposed, parameters to confirm in status.md decision 2]

| Step | Where | What |
|---|---|---|
| 1. Network and facilities | `network/build_network.py` (laptop, osmnx) | The OSM drive network (largest strongly connected component), with travel time from speed limits. Hospitals and fire and EMS stations are snapped to the nearest node within 300 m. Writes `nodes.csv`, `links.csv` (directed, with `seg_id` shared by both directions) and `facilities.csv`. |
| 2. Obstacles | `network/snap_obstacles.py` | Takes any obstacles CSV in the export schema and finds the nearest segment (`road_segment_id`, `snap_distance_m`). Obstacles that are `active` or `verified` within 25 m are included. A blocked obstacle closes its segment. A partial one multiplies travel time by `network_cost_factor`. |
| 3. Impact and clearing order | `network/network_impact.sas` (CAS `optNetwork.shortestPath`, by group) | Response time is the shortest path from the nearest facility (a super-source) to every intersection. An unreachable intersection costs a 30-minute penalty. Scenarios are the base case, all obstacles, and each obstacle alone (`priority_score` = 0–100 of its isolated impact). Then comes **greedy clearing**, where each round clears the obstacle that lowers total cost the most (`clearing_rank`, `clearing_benefit_min`). |
| Outputs | CAS `Public` (promoted, plus `.sashdat`) | `KL_NET_RESULTS` (obstacles with `priority_score`, `clearing_rank`, `isolated_added_min`, `isolated_cut_off`, `impact_summary`) and `KL_NET_RECOVERY` (mean response time and cut-off intersections after each clearing step) |

Demo run with simulated obstacles in Panama City, FL. The network had 1,664 intersections and 9 facilities. 7 obstacles were included, and 1 `pending_review` obstacle was correctly left out. With all of them blocked, mean response time went from 2.457 to 2.472 min, and no intersection was cut off. The clearing order put two obstacles (11.9 and 9.3 intersection-minutes) far above the rest.

CASL notes.
- Use `action result=x / ...`.
- `datastep.runCode` without input needs `single='YES'`. Otherwise it runs one copy per thread.
- FedSQL has no `IN (subquery)`.
- An empty `{}` is a list, and not a dictionary.

### 2.3 Obstacle type vocabulary, draft v0.2 [Proposed]

The vocabulary is built from the two open drone disaster datasets (verified 2026-10-13). Gaps were filled for layers that don't use imagery.

**Source class lists.**

| RescueNet (Hurricane Michael, 4,494 images, 3000×4000) | FloodNet (Hurricane Harvey, 2,343 images) |
|---|---|
| 0 Background (*debris and sand are merged in here*) | 1 Background |
| 1 Water | 2 Building Flooded |
| 2–5 Building: No / Minor / Major Damage / Total Destruction | 3 Building Non-Flooded |
| 6 Vehicle | 4 Road Flooded |
| 7 Road-Clear | 5 Road Non-Flooded |
| 8 **Road-Blocked** (debris *or* flood) | 6 Water · 7 Tree · 8 Vehicle · 9 Pool · 10 Grass |
| 9 Tree · 10 Pool | |

Both are **pixel-mask segmentation** datasets with no bounding boxes, taken from DJI Mavic Pro drones. FloodNet is under CDLA-Permissive 1.0. RescueNet's article is CC BY 4.0, but the article doesn't state the dataset's licence, so it needs checking on Figshare. [Open]

**Proposed vocabulary.**

| `type` | `cause` values | Default passability | Safety-critical | Vision source class | Other layers | Hackathon build |
|---|---|---|---|---|---|---|
| `road_blocked` | `debris`, `tree`, `flood`, `vehicle`, `structure`, `power_line`, `unknown` | blocked | if `cause = power_line` | RescueNet 8, with `cause = unknown` | Language and voice refine the cause | **Yes** (cause = `unknown`) |
| `road_flooded` | `flood` | blocked | no (see note) | FloodNet 4 | Gauges, 911 | **Yes**, if flooding is in scope |
| `road_damaged` | `washout`, `collapse`, `sinkhole`, `unknown` | blocked | yes | none in either dataset | Language, 511 | Way ahead |
| `vehicle_on_road` | `disabled`, `abandoned`, `unknown` | partial | no | RescueNet 6 or FloodNet 8, only where it overlaps a road | 911 and CAD | **Yes** |
| `structure_on_road` | `collapse`, `debris` | blocked | yes | RescueNet 5 (total destruction) next to a road | Language | Optional |
| `hazard_power_line` | `power_line` | blocked | **yes, never cleared automatically** | none | Utility feeds, 911, language | Way ahead |
| `other` | free text in the description | unknown | review | none | Any | Reserved |

Every type stays in the vocabulary so the schema is stable. The hackathon build only *produces* the ones marked Yes.

Notes.
- `road_flooded` and `road_blocked` with cause `flood` overlap. FloodNet can tell flooding apart and RescueNet can't. Keep both until the theme confirms whether flooding is in scope. [Open]
- **Some classes are context.** Road-Clear and Road Non-Flooded are useful as *negative evidence* for clearing (§3.1). Building damage is context for review.
- **Power lines, road damage and sinkholes don't appear in any imagery dataset.** Those types depend on the language, voice and structured layers.

---

## 3. Consolidation logic

### 3.1 Lifecycle [Proposed]

```
reported ─► pending_review ─► verified ─► active ─► cleared
    │              │                         │
    └──► rejected ◄┘                         └──► expired (no reconfirmation within type TTL)
```

- **Clearing evidence** can be an explicit "cleared" report, a reviewer or field-crew action, a closure in a structured feed, or **negative evidence**. Negative evidence is a later imagery pass over the location with no detection.
- `safety_critical` obstacles are never cleared or expired automatically. They need a person.
- `expired` and `cleared` are different. Expired means there has been no recent confirmation, and reviewers should be able to see it.
- *Hackathon build:* clearing comes from negative evidence on a re-flight and from reviewer action. Clearing through reports or feeds is way ahead.

### 3.2 Confidence [Proposed]

`confidence = f(extraction score, source reliability, corroboration, recency decay)`

| Threshold band | Action |
|---|---|
| High | Publish automatically as `active`, unless `safety_critical`, which goes to review |
| Middle | `pending_review` |
| Low | Hold as `reported`. Not shown on the map. May merge later. |

Reviewer outcomes update **source reliability**, which defends against spam. They also become labeled training data. [Proposed]

*Hackathon build:* confidence is the model score, raised by repeat detections across flights and lowered with age. Source reliability and cross-channel weighting are way ahead.

### 3.3 Matching and duplicates [Proposed]

A new report merges into an existing obstacle when three conditions hold. The **distance is within the combined location uncertainty**, the **types are compatible**, and the **time windows overlap**. Corroboration from a *different* channel counts for more than repeats from the same channel. If the conditions don't hold, the report creates a new obstacle.

### 3.4 Implementation (`pipeline/consolidate.py`, 2026-10-17) [Proposed, parameters to tune with the team]

It uses V2 snapshot semantics (P3). Each run reads `state.gpkg`, applies new evidence and writes the new state atomically.

| Step | Rule implemented in the hackathon build |
|---|---|
| Inputs | V-4 batches (`report_points`, `report_footprints` and **`coverage`**, the surveyed footprint, which V-4 now writes). An optional reviewer decisions CSV (`obstacle_id, decision, reviewer, decided_at, note`), with decisions `verify`, `reject`, `clear` and `reopen`. |
| 1. Decisions first | Human authority comes first. Verify gives `active`, reject gives `rejected`, clear gives `cleared` and reopen gives `pending_review`. *Simplification:* `verified` is folded into `active`, because a verified obstacle is published. |
| 2. Matching (§3.3) | The obstacle must be open (`reported`, `pending_review`, `verified` or `active`) and of the same or a compatible type (road_blocked and road_flooded are compatible). It must have been observed within the type's TTL of its last confirmation. The **footprints must lie within the combined location uncertainty**, for example 3 m + 3 m. Nearby fragments from one flight merge into one obstacle. |
| Footprint | **The union of the obstacle's footprints from its most recent pass.** A new flight replaces the extent, and fragments within one flight add up. |
| 3. Confidence (§3.2) | Noisy-OR of the supporting reports' confidences, each decayed by age with a half-life set per type: 1 − Π(1 − cᵢ·0.5^(ageᵢ/half-life)). Repeat sightings raise it, and time lowers it. |
| 4. Bands | **0.95 or higher gives `active` (published automatically)**, unless safety-critical. **0.50 or higher gives `pending_review`.** Anything lower stays `reported`, held back and off the map. One vision sighting (about 0.6–0.9) goes to review (P15). A confirming re-flight makes it active. Obstacles a reviewer decided keep that decision. |
| 5. Negative evidence | An open obstacle with at least 80% of its footprint inside a **later** flight's coverage, and no matching report, becomes `cleared`. This happens after `--clear-after` passes, 1 by default. **A safety-critical obstacle goes to `pending_review` instead**, because a person must clear it. |
| 6. Expiry | No reconfirmation within the type's TTL gives `expired`. **This never applies to safety-critical obstacles**, which go to review. |
| Type rules (§2.3) | TTL h / half-life h / safety: road_blocked 72/48/no · road_flooded 48/24/no · vehicle_on_road 12/6/no (cost factor 3) · road_damaged, structure_on_road, hazard_power_line: no TTL / 168 / **yes** · other 24/12/no |
| Outputs | `state.gpkg` holds `obstacles` (points), `obstacle_footprints`, `reports` (all of them, with `obstacle_id`), `coverage` (all flights) and `events` (the audit trail). `exports/` holds **`eoc_active`** (what the EOC map shows) and **`review_queue`** (sorted by `priority_score`, then confidence), as GeoJSON, shapefile (with aliases of at most 10 characters) and CSV, plus `run_summary.json`. |

**Lifecycle scenario test** (`pipeline/tests/scenario_lifecycle.py`, with synthetic coordinates and simulated times).

| Run | Evidence | Result |
|---|---|---|
| Oct 10 15:00 | Flight A over site 1 (RescueNet 12280) and site 2 (11358) | 3 obstacles went to `pending_review`. Site 2's blockage and an adjacent 44 m² fragment merged into one 1,211 m² obstacle (conf 0.94). |
| Oct 10 21:00 | Flight B re-flew site 1. A reviewer verified the site 2 blockage and rejected a parked vehicle. | Site 1 went from conf 0.87 to **0.97 and was published automatically as `active`**. Site 2 became `active` through the reviewer. The vehicle became `rejected`. |
| Oct 11 21:00 | Flight C over site 1, now clean (16088) | Site 1 was **`cleared` by negative evidence**. A new vehicle went to review. |
| Oct 14 15:00 | No new flights | The site 2 blockage **`expired`** (72 h), and the vehicle `expired` (12 h). 18 audit events in total. |

The test found a bug, which was fixed. A merge replaced the obstacle footprint with the latest *fragment*, so a 1,166 m² blockage collapsed to 44 m². Footprints are now the union of the latest pass.

**Not yet exercised:** the safety-critical paths (no safety-critical type comes from vision), `clear` and `reopen` decisions, and cross-channel corroboration (way ahead). **Open:** tune the bands, TTLs and half-lives with the team.

---

## 4. Contact layers

### 4.1 Layers [Proposed]

| Layer | Inputs | Extraction | Scope |
|---|---|---|---|
| **Vision** | Drone photos, made into an ODM orthophoto | Segmentation or detection (ONNX, ESP) | **Build** (§4.3) |
| Vision, other sources | Satellite, traffic cameras, citizen photos | Same models, different georeferencing | Way ahead |
| **Language** | Email, SMS, 311 forms, social media | Text extraction and geocoding | Way ahead (§4.4) |
| **Voice** | Radio, 911 and phone calls | Speech-to-text, then the language layer | Way ahead (§4.4) |
| **Structured feeds** | 911/CAD, DOT 511/WZDx, Waze for Cities, sensors, NWS | Field mapping | Way ahead (§4.4) |

### 4.2 Report record, the format every layer converts to [Proposed]

It is drafted in §2.1 under "Related table: reports". Each layer document must show how its raw input maps to those fields.

### 4.3 Vision layer step contracts (details in `cv_recommendations.md`)

| # | Step | Platform | Fallback | Output | Status |
|---|---|---|---|---|---|
| V-1 | Photogrammetry | ODM (Docker) | n/a | GeoTIFF and `raster_contract.json` | **Done**, smoke-tested |
| V-2 | Tiling | Python and GDAL | n/a | 640×640 BGR tiles and `tile_manifest.csv` | **Done** (`cv/tile_orthophoto.py`) |
| V-3 | Detection or segmentation | SAS ESP (ONNX) | onnxruntime | `detections.csv` (boxes or mask blobs, see the note below) | **Fallback done** for boxes (`cv/score_tiles.py`, where the COCO model found 0 of 6) and for segmentation (`cv/score_tiles_seg.py`, where the RescueNet SegFormer found **5 of 6 cars at 2 cm, with 0 false Road-Blocked**). ESP pending. |
| V-4 | **Mask to features (redesigned, P17)** | ArcPy (`RasterToPolygon`, `cv/arcpy_mask_to_features.py`, **untested**) | **`cv/mask_to_features.py` (tested)** | Report records (§4.2) as points and footprint polygons | **Done in Python on 2026-10-17.** The ArcPy version is waiting for a test on the team VM. |

The smoke test results (2026-10-13) are in `cv_recommendations.md` under Results.

**The tile size is the model's fixed input size.** It is 640 for the YOLO example and 1024 for the RescueNet SegFormer. Overlap is about 20–25% of the tile size.

**tile_manifest.csv:** `tile_id` (the same as the ESP event `id`), `source_raster_id`, `x_off`, `y_off`, `width`, `height`, `valid_fraction`

**detections.csv:** `tile_id`, `det_idx`, `label`, `class_id`, `score`, `x`, `y`, `w`, `h` (tile-local pixels, top-left origin), `model_name`, `model_version`, `scored_at`

The full-raster pixel is (`x_off + x`, `y_off + y`). The GeoTIFF geotransform is then applied to it.

**V-4 redesign for segmentation (P17, 2026-10-17).** The original V-4, the "ArcPy conversion layer", existed to combine *box* pixel coordinates with the GeoTIFF's georeferencing. A box detector outputs only rectangles in tile pixels. Segmentation reduces that bookkeeping, because the stitched class map (`classmap.tif`) is itself a georeferenced GeoTIFF. It has the same CRS and transform as the orthophoto, which was verified on Brighton. The location still doesn't travel inside each tile's mask, since an ESP event carries only an `id` and the image. V-4 therefore remains a step of its own, now a **raster-to-vector** conversion.

1. **Georeference.** Combine the tile masks with `tile_manifest.csv` into one stitched, georeferenced class map, or a geotransform per blob.
2. **Vectorize.** Turn each Road-Blocked or Vehicle blob into a **footprint polygon**, a **centroid point**, or both. ArcPy `RasterToPolygon` does this, with `rasterio.features.shapes` as the Python fallback. This keeps ArcPy in the pipeline for the task it does best.
3. **Attribute.** Attach the report-record fields from §2.1 (type, cause, passability, confidence, location uncertainty, observed_at, source, evidence_ref, model version).
4. **Filter.** Drop blobs that aren't on a drivable road, using the road-centerline filter (P11).
5. **Write** the result in the agreed storage format (open, see §7).

**V-4 implementation (2026-10-17).** `score_tiles_seg.py` now also writes `confidence.tif`, which holds the maximum softmax × 250 and is georeferenced like `classmap.tif`. What `cv/mask_to_features.py` does:
- It finds blobs on the **full stitched raster**, so there are no duplicates at tile seams. The minimum footprint is 4 m² for Road-Blocked and 2 m² for Vehicle.
- It writes a footprint polygon (`rasterio.features.shapes`, simplified by 1.5 px) and an interior point (`representative_point`).
- It fills the §2.1 report fields. These are report_id, channel, source_id, received_at, observed_at (the ODM capture time), the type, cause and passability guesses, location_uncertainty_m (max(ODM ce90, 3 m)), extraction_confidence (mean pixel confidence), evidence_ref (the classmap pixel window) and model_or_parser_version (model folder, built-in threshold, ONNX SHA-256). It also adds class_label, footprint_area_m2, on_road, road_filter, road_dist_m, map_x/map_y/map_crs and lat/lon.
- **Road filter (P11).** It takes `--roads <file>` or `--osm`. The OSM option uses all OpenStreetMap `highway` ways and keeps the drivable types. **`service=parking_aisle`, footways, paths and cycleways are excluded.** The result is cached as `roads_osm.gpkg`, and blobs within 5 m are kept. Without centerlines, the fallback keeps Road-Blocked blobs, since the model's labels already mark them as road. Other classes need at least 50% road in a ring around them. The method used is recorded for each feature.
- **Storage (proposed, an open item under P17).** `obstacles.gpkg` (WGS84) has the layers `report_points`, `report_footprints` and `filtered_out`, which is the audit trail of dropped candidates. The exports are `shapefile/*.shp` (fields renamed through `field_aliases.csv` to at most 10 characters), `report_points.csv` (lat/lon) and `*.geojson`. Empty layers are still written with the full schema, because "no obstacles" is an explicit result.
- The ArcPy version, `cv/arcpy_mask_to_features.py`, has the same schema and writes a file geodatabase. It is **untested**. One known difference is that its shapefile export uses ArcGIS's automatic 10-character truncation instead of `field_aliases.csv`.

**V-4 tests (2026-10-17).**

| Test | Result |
|---|---|
| Brighton 2 cm orthophoto, champion model, `--osm` | 13 drivable OSM ways. **6 vehicle candidates, all 11–45 m from drivable roads, were correctly filtered out** as parked (listed in `filtered_out`). 0 obstacles. All outputs (GPKG, SHP, CSV, GeoJSON) were written and are valid when empty. |
| Brighton, mask fallback | 3 of 6 vehicles kept. This confirms the fallback can't tell parking lots from roads. |
| RescueNet test 12280 with synthetic georeferencing (`cv/tests/make_synthetic_georef.py`) | 1 Road-Blocked polygon, a true detection. **It found 2 of 2 labeled blockages, with a footprint-to-label IoU of 0.92.** |
| RescueNet test 11358 with synthetic georeferencing (baseline IoU on this image: 0.05) | It found the labeled blockage (IoU 0.69) and 1 small false polygon (44 m²). 1 vehicle was kept and 1 dropped. |
| Bug found by the test, and fixed | The fallback's ring test dropped every Road-Blocked blob, because the surroundings of a blocked road aren't road. |

**Note.** The target model form is semantic segmentation with blob splitting (P9). A mask blob is written in the same `detections.csv` shape. Its bounding box goes in `x, y, w, h`, with optional `centroid_x`, `centroid_y` and `area_px`. V-4 and everything after it are therefore identical for both model forms.

#### Ingest routing: two lanes, one GeoTIFF contract (P22) [Proposed, 2026-10-26]

| Input | Lane | Checks and outcome |
|---|---|---|
| GeoTIFF with CRS and geotransform | Already georeferenced | Contract validation (`validate_geotiff.py`), then tiling |
| Folder of overlapping photos, `keylucent ingest --survey` | Survey (ODM) | Orthophoto at about 2 cm, then contract validation |
| Single photo, `keylucent ingest --frame` | Fast (direct georeferencing) | Needs altitude, focal length and sensor size, or it is **rejected** for having no GSD. The gimbal must be within about 5–10° of straight down, or it is **rejected** as oblique. It needs GPS, or it is **rejected** unless `--simulated-origin` is given. |

By default the lane is detected from the input type, and the operator can force a lane. One flight can use both lanes.

**Fast-lane output.** The fast lane writes a **new north-up GeoTIFF**. The image is rotated by its yaw and resampled, because the pipeline assumes no rotation. The original JPEG is kept unchanged as evidence. Provenance goes in tags or a sidecar file. It records the lane, the source file and its SHA-256, the GSD and the estimated location error (from the GPS class and the altitude and tilt). The location error becomes `location_uncertainty_m` for consolidation. Two other formats were rejected. A JPEG with extra EXIF doesn't work, because GIS tools don't place images from camera GPS. A JPEG with a world file would be a second format for the tiler.

### 4.4 Way ahead: other contact layers [Way ahead]

Each layer converts to the same report record (§2.1), with its own `channel` value. This is where to start if the stretch goal is reached.

| Layer | Converts to a report by | Hardest part | SAS fit (verified installed, §5.1) |
|---|---|---|---|
| Language | Extracting type, cause, place and time from text | Geocoding vague place descriptions | Text mining, parsing, rule scoring |
| Voice | Transcribing, then following the language path | Noisy audio, and the lag between observation and report | ESP Whisper ONNX example, CAS audio |
| Structured feeds | Mapping fields one to one | Getting access to feeds | Plain data ingest (CAS, PROC HTTP) |
| Other imagery | The same computer vision models | Different georeferencing (satellite, oblique cameras) | Same as vision |

**Structured feeds** are the easiest stretch candidate. They need no AI extraction, and they are the main source of "cleared" signals.

---

## 5. Platform-exclusive outputs

| Output | Exclusive to | Substitutable? | Notes |
|---|---|---|---|
| Live operational layer for an EOC or local government | ArcGIS Online or Enterprise | **No** (V1 only) | V2 removes this dependency |
| ArcPy conversion | ArcGIS Pro | The logic is (GDAL). **It isn't if judged on ArcPy use.** | Keep the math in plain Python with a thin ArcPy wrapper |
| Network impact | None | **Yes**: Network Analyst, QGIS, networkx or SAS | A softer limit than first assumed |
| Real-time stream scoring | SAS ESP | The output is. **The "real-time streaming" story isn't.** | Batch scoring with onnxruntime gives an identical `detections.csv` |
| CAS tables | SAS Viya | Yes | CSV or Parquet |
| Grafana live computer vision dashboard | ESP with Grafana plugins | Partly | |

### 5.1 SAS Viya tenant capabilities (verified 2026-10-13 through SAS MCP)

- **Tenant.** The hackathon's SAS Viya environment. Its address has been removed, and it was deleted after the event.
- **Access window.** 2 pm to 2 am local time, every day, 12 hours per team. Outside the window the tenant returns HTTP 502.
- **MCP.** sas-mcp-server 1.18.0 in stdio mode, installed locally and not part of this repository. The server **refreshes** the hourly access token by itself, using the cached refresh token. If that fails because the refresh token expired or was revoked, re-run `uv run --no-sync sas-mcp-login` in the server's folder, sign in and paste the code into the terminal.

| Area | Available | Relevance |
|---|---|---|
| CAS | 1 server (`cas-shared-default`), **2 workers**, 158 action sets installed | Data store and analytics |
| Caslibs | `CASUSER(...)` (personal), `Public` (shared and writeable), `Models`, `ModelPerformanceData`, `Formats`, `Samples` | `Public` holds shared team data. `CASUSER` is personal scratch space. |
| Compute contexts | SAS Studio, Job Execution, Data Mining, Model Manager, Intelligent Decisioning, Visual Forecasting, plus service contexts | Model management and decisioning are licensed |
| `deepLearn`, `deepNeural` | Installed | Computer vision training (DLPy UNet or YOLO), relevant to P9 |
| `image`, `bioMedImage` | Installed | Image loading and preprocessing in CAS |
| `audio` | Installed | Voice layer (way ahead) |
| `textMining`, `textParse`, `textRuleScore`, `sentimentAnalysis` | Installed | Language layer (way ahead) |
| `network`, `networkOptimization` | Installed | **Network impact (§2.2)** can run in SAS |
| `astore`, `modelPublishing` | Installed | Publish trained models for scoring |
| PROC PYTHON (compute) | **Yes.** Python 3.12.12 on Linux (hosted on Azure). `requests`, `numpy`, `pandas`, `swat`, `onnxruntime` and `geopandas` are present. **`dlpy` and `arcgis` are not.** | Consolidation and conversion logic, and onnxruntime scoring, can run inside SAS |
| Outbound HTTPS | **Yes.** The arcgis.com REST API is reachable (HTTP 200). | V1 can publish to an ArcGIS hosted layer from SAS through REST (`applyEdits`), without the `arcgis` package |
| Shell or Docker (`XCMD`) | **No** (`NOXCMD`) | ODM can't run in SAS. It stays local or on an external VM. |
| General-purpose VM | **No.** This is a managed Viya tenant, not IaaS. | The V1 "persistent server" would be an always-on ESP project plus scheduled SAS jobs |
| ESP | Not reachable through MCP (no ESP tools) | Managed in ESP Studio |
| GPU for CAS training | **Unknown** | Check before planning computer vision training in Viya |
| Model Manager | **Yes.** The app is up, with repositories `Public` and `DMRepository`. **It stores ONNX files.** A round trip was verified on 2026-10-13, and the 55 MB champion was verified on 2026-10-23. Custom properties are stored. Setting a champion requires the project's output variables to be a subset of the model's outputs. | Model registry and champion and challenger (D11, D21) |
| Publishing destinations | Only `maslocal` (MAS). **There is no ESP destination.** | ESP deployment means a manual import in ESP Studio |
| Visual Analytics | **Yes.** The app and reports service are up. Reports can be built through SAS MCP (`create_report`, `apply_report_operations`, `export_report` to PNG or PDF). Controls and filters can't be wired through the API, and a report can have only one text object. | Before and after report (D11, D21) |

**Feasibility probes (2026-10-23).**

| Probe | Result | Consequence |
|---|---|---|
| PROC PYTHON packages | geopandas 1.2.0, shapely 2.1.2, pyogrio 0.13.0, pyproj 3.8.0, pandas 3.0.6, numpy 2.5.3, onnxruntime 1.30.0, PIL 12.3, swat 1.18.1. Missing: fiona, rasterio, osmnx, cv2 | `pipeline/consolidate.py` uses only geopandas, pandas and shapely, so it **can run in SAS unchanged** |
| `pip install --target /tmp/...` | **Works.** rasterio 1.5.2 and opencv-headless 5.0 installed in 7 s. `/tmp` lasts only for one compute session, so each job reinstalls. | The V-4 conversion (`mask_to_features.py`) can also run in SAS. osmnx can be installed the same way. |
| CSV to CAS, promoted to `Public` | **Works**, with a DATA step to CAS and `proc casutil promote`. Run `caslib _all_ assign;` first. | The central obstacle CSV package can become a shared CAS table for VA, network optimization and ESP |
| A tile in a CAS row | **Works.** A 1024² JPEG fits as a base64 `varchar` (1.25 MB), with georeferencing columns on the same row. It is loaded by `proc casutil load file=` (`importoptions=(filetype='csv' varchars=true)`). DATA step strings are limited to 32 KB, so the DATA step can't do it. | A self-describing tile table is feasible as the ESP feed. ESP would decode base64 to a blob, which still needs checking in ESP. |
| File handoff from compute to CAS | The CAS caslib folders (`/cas/data/caslibs/...`) are **not visible** from compute. The compute home `/export/viya/homes/<user>` is. | Get data into CAS through `casutil load file=` uploads, or CAS REST from the laptop. Writing files into caslib paths won't work. |
| `image` action set | Loads, but `dlJoin` is not permitted | The other tile path (`image.loadImages` into a binary column) works only if the files sit in a caslib path |

**ESP feed table `Public.KL_TILES`** [Proposed, built 2026-10-23 as `sas/upload_tiles.py`]. It has one row per tile. Rows are appended per upload batch from the operator laptop, through a staging upload, a CAS append and a byte-identical check.

| Column | Meaning |
|---|---|
| `tile_id` | `<source_raster_id>/<tile index>`, unique |
| `batch_id`, `ingested_at` | The upload batch. ESP can pick up new batches by these. |
| `source_raster_id`, `observed_at` | The orthophoto or flight, and the flight time |
| `crs`, `ulx`, `uly`, `px_size_x`, `px_size_y` | Georeferencing: `map_x = ulx + col·px_size_x`, `map_y = uly + row·px_size_y` (north-up) |
| `tile_size`, `width`, `height`, `valid_fraction` | The tile is `tile_size`² (zero-padded). Width and height give the real content size. |
| `center_lon`, `center_lat` | The tile center in WGS84, for maps and sanity checks |
| `image_format`, `image_sha256`, `image_b64` | The tile file as base64. PNG by default, identical to the local scoring input. ESP decodes it to a blob. |

CAS REST calls from the laptop must send **no cookies** with a bearer token. With the gateway cookie, the call returns 403.

---

## 6. Decision log

| ID | Date | Decision | Status |
|---|---|---|---|
| D1 | 2026-10-13 | A standard data contract between every stage | Decided |
| D2 | 2026-10-13 | ArcGIS is the target platform for end users | Decided |
| D3 | 2026-10-13 | Use SAS Viya where practical and keep local fallbacks | Decided |
| D4 | 2026-10-13 | Two versions: V1 persistent ArcGIS feed and V2 snapshot export | Decided |
| D5 | 2026-10-13 | Network impact runs after consolidation, with the solver chosen by availability | Decided |
| D6 | 2026-10-13 | Work backwards: workflows, then the end-state contract, then layer contracts, then layers one at a time | Decided |
| D7 | 2026-10-13 | Drone imagery is the first contact layer | Decided |
| D8 | 2026-10-13 | The ODM orthophoto must pass the GeoTIFF contract before computer vision | Decided |
| D9 | 2026-10-13 | Scope: build only the drone and photogrammetry lane. Design shared formats for all contact layers. The others are way ahead, as a stretch if time allows. Agreed with the team and the mentor. | Decided |
| P1 | 2026-10-13 | Layers produce *reports*, and consolidation produces *obstacles* | Proposed |
| P2 | 2026-10-13 | Four contact layers (adding structured feeds). Voice goes through language. | Proposed |
| P3 | 2026-10-13 | V2 reads the previous export back in as state | Proposed |
| P4 | 2026-10-13 | A lifecycle with expiry and negative evidence. Safety-critical obstacles are never cleared automatically. | Proposed |
| P5 | 2026-10-13 | The review queue is ordered by network-impact priority | Proposed |
| P6 | 2026-10-13 | Obstacle record v0.2: reports in a related table, no list fields, `review_state` merged into `status` | Proposed |
| P7 | 2026-10-13 | `type` and `cause` split. Vocabulary v0.2 seeded from RescueNet and FloodNet. | Proposed |
| P8 | 2026-10-13 | Snapping is done by the network solver and not stored on the obstacle. `direction` is deferred (default both). | Proposed |
| P9 | 2026-10-13 | The vision target is semantic segmentation with blob splitting (not instance segmentation). Box detection is the fallback. Both write the same `detections.csv`. | Proposed |
| P10 | 2026-10-13 | Candidate for the voice layer: the ESP Whisper ONNX example | Way ahead (per D9) |
| P12 | 2026-10-13 | The stock COCO YOLOv7-tiny is rejected for production use. It found 0 of 6 cars in top-down images at 5 cm and 2 cm. It is kept only as a plumbing test model. | Proposed (smoke-test evidence) |
| P11 | 2026-10-13 | V-4 adds a road filter before assigning road obstacle types. The segmentation test showed the mask alone can't separate parking lots from through-roads, so road centerlines (for example from OSM) are used. | Proposed |
| P13 | 2026-10-13 | The RescueNet SegFormer (ONNX, 1024²) is the working candidate model for V-3. It found 5 of 6 cars at 2 cm, with 0 false Road-Blocked. Its licence must be confirmed before submission. | Proposed (smoke-test evidence) |
| P14 | 2026-10-13 | Orthophotos for computer vision are built at about 2 cm per pixel. The model found nothing at 5 cm. | Proposed (smoke-test evidence) |
| D11 | 2026-10-13 | Compute split (formerly P16). Train and evaluate on the local RTX 5070 Ti. Use SAS Model Manager for the registry and champion and challenger, VA for before and after visuals, and ESP for scoring. A UNet trained in SAS is a stretch challenger (`ml_plan.md`). | Decided |
| D12 | 2026-10-13 | Train SegFormer-B2 from NVIDIA's public pretrained weights. Their non-commercial (research and evaluation) licence is accepted because the project is currently non-commercial. **Revisit if commercial:** retrain from a permissively licensed base. | Decided |
| D13 | 2026-10-13 | ESP deployment by manual import in ESP Studio, because the tenant has no ESP publishing destination | Decided |
| D14 | 2026-10-14 | Training starts from NVIDIA's Cityscapes-1024 SegFormer-B2, with a 3× loss penalty on Road-Blocked. Each run gets at most 8 h of GPU time, in sessions that can be paused and resumed whenever the GPU is free (`ml_plan.md` Phase 4). | Decided |
| D15 | 2026-10-14 | A penalty pilot at 1× showed the penalty shifts the decision bias and leaves the learned quality unchanged. Run 1 continues at 3×, and the over-flagging is removed with a Road-Blocked threshold (a logit offset folded into the ONNX). | Decided |
| D16 | 2026-10-14 | Amends D14 #12. No early stopping (patience 40), and the top 10 checkpoints are kept. The final checkpoint is chosen by the best **calibrated** Road-Blocked IoU on validation, instead of the raw IoU. | Decided |
| P18 | 2026-10-17 | Consolidation implemented as in §3 (`pipeline/consolidate.py`, §3.4). It covers matching, noisy-OR confidence with decay, the bands (0.95 and 0.50), negative evidence from V-4 coverage, TTL expiry, safety-critical obstacles never closed automatically, a reviewer decisions CSV, an audit trail, and the EOC and review exports. Parameters to tune with the team. | Proposed |
| D20 | 2026-10-17 | Phase 5 complete. The champion (B2 run 1b ep7, k=2, fp16 ONNX 55 MB) on test v1 found 43 of 53 blockages against the baseline's 37 of 53. Blocked called clear: 8.7% against 12.5%. RB IoU 0.501 against 0.448 (not significant). It raised more false alarms on hard negatives (6/10 against 2/10), which are routed to review (P15). The champion goes forward to Model Manager and ESP. | Decided (evidence) |
| P17 | 2026-10-17 | V-4 redesigned for segmentation. The georeferenced mask becomes vector features (ArcPy `RasterToPolygon` or rasterio), then report-record attributes, then the road filter, then storage. This replaces the box-based "ArcPy conversion layer" of the original spec. | Proposed (team agreed the concept, storage format open) |
| D19 | 2026-10-15 | B3 (0.337) did not beat B2 run 1b (0.361), and the difference was not significant. Model size is not the bottleneck. The champion is B2 run 1b epoch 7 with a Road-Blocked threshold of k=2. B3 is kept only as a challenger record. | Decided (evidence, by the agreed rule) |
| D18 | 2026-10-15 | Paired bootstrap of run 1b against the baseline: −0.031 [−0.062, −0.004], a real gap. Next, train SegFormer-B3 (64M) from Cityscapes with the balanced and hard-negative recipe, for 28 epochs with full-validation selection and a 10 h budget. Then compare it in pairs against the baseline and run 1b. | Decided |
| D17 | 2026-10-15 | Run 1 failed the full-validation gate (RB IoU 0.343–0.356 against 0.392, and false alarms on 20–25% of clean scenes against 14%). Run 1b fine-tunes from run 1 epoch 39 with hard-negative and vehicle crops, a 1× penalty, 1/5 of the learning rate and 12 epochs. Validation and selection happen every epoch on the **full validation set**, which has the natural class balance. | Decided |
| D21 | 2026-10-23 | Phase 6 complete. The Model Manager project "KeyLucent - Road Blockage Segmentation" holds the champion (B2 run1b ep7 with its ONNX), the B3 challenger and a baseline record, with metrics and lineage properties. The VA report "KeyLucent - Model before vs after" is built from CAS `Public` tables (`ml_plan.md` Phase 6). | Decided (done) |
| D22 | 2026-10-23 | **CSV is the central interchange format** after consolidation and before any GIS. It covers obstacles, reports and events, with WGS84 lat/lon and `footprint_wkt`. GPKG, GeoJSON and SHP are derived exports. | Decided (team, 2026-10-23) |
| D23 | 2026-10-23 | **Delivery is modular and works with any GIS.** Every stage can be tested without ArcGIS (in QGIS or VA). ArcGIS is optional. There is no dependency on Network Analyst or a live ArcGIS server. | Decided (team, 2026-10-23) |
| P19 | 2026-10-23 | Network impact runs in SAS `optNetwork` on an OSM network. The priority score comes from isolated impact, plus a greedy clearing order (§2.2 implementation). | Proposed (built, parameters pending) |
| P20 | 2026-10-23 | Demo area Panama City, FL (Hurricane Michael, matching RescueNet). Every demo location is labeled simulated. | Proposed (status.md decision 1) |
| P21 | 2026-10-23 | Ingestion: the operator laptop runs ODM and tiling, and uploads self-describing tiles to CAS `Public.KL_TILES`. ESP reads from CAS. | Proposed (built up to CAS, ESP side in progress) |
| D24 | 2026-10-26 | Demo area **Panama City, FL** for every simulated layer (replaces P20) | Decided (team) |
| P22 | 2026-10-26 | **Two input lanes, one contract.** The pipeline needs a north-up georeferenced raster (CRS and GSD), which doesn't have to be an orthophoto. The survey lane is an ODM orthophoto (accurate and slow). The fast lane is a single frame georeferenced directly from EXIF and XMP (GPS, relative altitude, gimbal, yaw, focal length). It takes seconds, has meters of error on consumer GPS and carries a larger `location_uncertainty_m`. **Evidence 2026-10-26:** RescueNet frames are single DJI Mavic Pro (FC220) frames with GPS stripped and XMP intact. The relative altitude is about 61 m and the gimbal pitch -89.9°, which gives a GSD of 1.99 cm/px from the metadata. That matches the 2 cm assumed by the synthetic fixture. The demo scenes use the fast lane, with simulated locations only. | Proposed |
| P23 | 2026-10-26 | **An operator tool with no AI assistant at runtime.** A `keylucent` CLI. Field mode runs fully offline (tile, score, extract, consolidate, then CSV and QGIS). Connected mode syncs to SAS Viya. | Proposed |
| P15 | 2026-10-13 | Vision Road-Blocked detections enter as `pending_review` by default. They are published automatically only above a confidence band set from evaluation. With the current model, 40% of blobs were false and 36% of blockages were missed. | Proposed (evaluation evidence) |

## 7. Open questions

- [x] Judging criteria and deadlines. The SAS checklist and video guidelines were read on 2026-10-23 and summarized in `docs/hackathon_plan.md` (not in this repository). **The SAS environment would be deleted on Oct 30. Videos, form and photo were due Nov 2.**
- [ ] Theme onboarding: which obstacle types are in scope, and which SAS components are required
- [ ] The final obstacle type vocabulary, with TTL, default passability and safety flag for each type (§2.3)
- [ ] Confirm P9 through the de-risk steps in `cv_recommendations.md` (segmentation ONNX in ESP, and DLPy UNet to ONNX)
- [x] RescueNet dataset licence: **CC0** on Figshare (2026-10-13)
- [ ] Licence and provenance of the `rbh227/rescuenet-segformer` model, which has no model card. If unclear, retrain on RescueNet ourselves.
- [x] Road-Blocked performance was measured on 16 RescueNet test images (2026-10-13). Pixel IoU 0.34, blob recall 9/14, blob precision 12/20, and 1 of 4 clean controls falsely flagged. Details are in `cv_recommendations.md` under Evaluation.
- [ ] Model path: improve the borrowed model with filters and thresholds, or fine-tune our own (Viya DLPy or PyTorch). The bar is to beat the evaluation baseline.
- [ ] ESP throughput for the 257 MB SegFormer on CUDA (tiles per second), to size realistic survey areas
- [x] Sources for the road network, critical facilities and demand data (§2.2). The OSM drive network and OSM hospitals and fire and EMS stations were chosen, with intersections as demand (2026-10-23). Curating facilities and weighting by population are pending (status.md decision 2).
- [ ] V1 obstacle store: an ArcGIS hosted layer alone, or a database (CAS or PostGIS) behind it?
- [ ] V2 required format: is a shapefile mandatory, or are CSV with GeoJSON or FGDB acceptable?
- [ ] Test `cv/arcpy_mask_to_features.py` on the team VM (ArcGIS Pro with Spatial Analyst) and compare it with the Python output
- [ ] **V-4 storage design** (P17). It was implemented as a proposal on 2026-10-17, with GPKG plus SHP, CSV and GeoJSON exports, and points plus footprints. The team was to confirm three points. (a) Geometry: obstacle **points** (as in §2.1), **footprint polygons**, or both, possibly as two layers. (b) The system of record: a **GeoPackage or a file geodatabase**, with shapefile and CSV as exports. (c) Shapefile compatibility: §2.1 already has no list fields (P6). The remaining work is field names of at most 10 characters (an alias table) and timestamps as ISO text.
- [ ] Is SAS ESP version 2025.06 or later? Does the source window accept encoded PNG or JPEG blobs?
- [x] The Viya URL and MCP stdio login work (2026-10-13). Capabilities are in §5.1.
- [ ] Is a GPU available to CAS for deep learning training?
- [ ] Can hackathon users schedule SAS jobs (for the V1 sweep) and `pip install` packages (dlpy, arcgis) into PROC PYTHON?
- [ ] Where to store ArcGIS credentials for SAS jobs, outside the code
- [ ] ArcGIS licensing for the team. Options were hackathon or Esri partner access, or a school or employer organization. Otherwise, one 21-day Pro trial, which needs a business or government email and gives 1 Professional Plus user, 3 Viewer users and 400 credits. Pro runs only on Windows. A shared VM was possible but not preferred (see the 2026-10-13 discussion).
- [ ] DLPy access path: local Python (SWAT to CAS), or PROC PYTHON in SAS Studio?
- [x] ESP compute: CUDA with 4 GB of VRAM and a 2-core CPU (confirmed 2026-10-13)
