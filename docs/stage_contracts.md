# ADIS: System design & stage contracts

> **Working document from the hackathon (October 2026).** It is kept as written, apart from removed addresses and paths. It records plans as they stood at the time, and some planned parts were never built. For example, scoring in SAS Event Stream Processing was planned and later replaced by a batch run. The [README](../README.md) describes the finished system.

**Role of this doc:** the system-wide view that ties everything together. Layer- or
step-specific details live in their own docs (see Doc map). This doc should
stay true for every layer; if a layer doc contradicts it, this doc wins until
the decision log says otherwise.

**Status tags:** **[Decided]** agreed by the team · **[Proposed]** recommended,
awaiting team decision · **[Open]** unresolved question · **[Way ahead]** designed
for in the shared formats, not built for the hackathon.

## Scope [Decided, D9]

**Build: the drone lane, end to end.** Drone photos → photogrammetry → CV →
pixel-to-map → consolidation → network impact → ArcGIS output.

**Design for, don't build: all other contact layers** (language, voice,
structured feeds, other imagery like satellite or traffic cams). They are
accounted for only where they affect the shared formats:
- `channel` values and fields in the report record (§2.1) that only they populate
- obstacle types and causes that only they can produce (§2.3)
- consolidation rules that assume multiple channels (§3)

Their implementation details stay at the "way ahead" level (§4.4). **Stretch:**
if the drone lane is finished early, pick up the next layer from §4.4.

| Area | Hackathon build | Way ahead |
|---|---|---|
| Contact layers | Drone imagery via ODM orthophotos | Language, voice, structured feeds, satellite/traffic cams |
| Report record | Populated by vision only | All channels |
| Consolidation | Merge repeat drone detections; clear via negative evidence on re-flights and reviewer action | Cross-channel corroboration, geocoding, source reliability |
| Obstacle types | Types with a vision source (§2.3) | Types only other layers can produce |
| Output | V2 snapshot (minimum); V1 live feed (target) | n/a |

## Doc map

| Doc | Scope |
|---|---|
| `docs/stage_contracts.md` (this) | Workflows, unified records, lifecycle, contact layers, platform tracker, decision log |
| `docs/cv_recommendations.md` | Vision layer: tiling, ONNX/ESP, model and training, Brighton smoke test |
| `docs/ml_plan.md` | Forward plan for training our own model: compute split, phases with gates, SAS registry/VA/ESP, experiment log |
| `docs/status.md` | **Start here:** current state, backlog, pending decisions |
| `docs/hackathon_plan.md` | Hackathon dates, video requirements, judging criteria → evidence, schedule to submission |
| `odm/README.md` | Photogrammetry step and GeoTIFF output contract |
| *(not planned)* other layer docs | Only if the stretch goal is reached; until then §4.4 covers them |

## Method: work backwards [Decided]

1. **Codify the workflows** (V1 persistent, V2 snapshot), see §1.
2. **Standardize what the end consumers need**: the obstacle overlay and network analysis, see §2.
3. **Derive what each contact layer must convert to**: the report record, see §4.
4. **Build and validate the drone lane** (§4.3). Other layers stay at way-ahead level (§4.4) unless time allows.

Each step's output is a written contract that the next step is checked against.

---

## 1. Workflows

### Shared core (both versions) [Proposed]

```
Contact layers ─► Extract ─► Report records ─► Consolidate ─► Obstacle records ─► Review ─► Network impact ─► Output
 (§4)                         (§4.2)            (§3)           (§2.1)              (§3.3)    (§2.2)            (V1/V2)
```

- **Contact layers produce *reports*, not obstacles.** One obstacle can be
  supported by many reports (radio + email + drone). Consolidation turns
  reports into obstacles. [Proposed]
- **Consolidation** = geocode → match to existing obstacles (merge or create)
  → recompute confidence → apply lifecycle rules. (Snapping to roads happens
  in the network step; see §2.1 audit.) *Hackathon build:* vision reports are
  already georeferenced, so geocoding is skipped; matching merges repeat drone
  detections of the same obstacle.
- **Network impact sits after consolidation** and is solver-agnostic: ArcGIS
  Network Analyst, QGIS (built-in tools / pgRouting / GRASS), networkx, or SAS
  network procedures. Same inputs, same output fields. [Decided]
- **Network impact output loops back**: `priority_score` also orders the human
  review queue (highest-impact items reviewed first). [Proposed]

### V1: Persistent, ArcGIS-hosted live feed (ideal)

```
Ingest services (always on) ─► core pipeline ─► consolidated obstacle store
   ─► ArcGIS hosted feature layer (upsert by obstacle_id) ─► EOC map / dashboard
   ◄─ reviewer + field-crew status updates (verify / clear)
```

- Triggered **per incoming report** (event-driven) plus a **scheduled sweep**
  for expiry and network-impact recompute. [Proposed]
- Publishes **upserts keyed on `obstacle_id`** (update in place, never
  re-append) via ArcGIS API for Python. [Proposed]
- The EOC never handles files; the layer is the product.
- **Platform-exclusive:** hosted feature layer + dashboard (ArcGIS Online/Enterprise).

### V2: Non-persistent snapshot export

```
Batch of reports + previous obstacle table ─► core pipeline ─► obstacles export (CSV + spatial file)
   ─► human imports into ArcGIS / QGIS
```

- **Still needs state between runs.** Without the previous run's obstacle table
  as input, every run starts empty and nothing can ever be marked cleared or
  merged. The exported table *is* the state; the next run reads it back. [Proposed]
- Runs on demand (or on a schedule); no server.
- **Format caveat:** shapefiles can't hold list fields, cap field names at 10
  characters, and store dates without time. Proposed exports: **CSV with
  WGS84 lat/lon** (imports via XY Table To Point) **+ GeoJSON or file
  geodatabase**; shapefile only if required, with lists flattened to
  `;`-delimited text and timestamps as ISO 8601 text. [Proposed]

### V1 vs V2 differences

| Concern | V1 Persistent | V2 Snapshot |
|---|---|---|
| Trigger | Event-driven + scheduled sweep | Manual / scheduled batch |
| State | Obstacle store (DB / hosted layer) | Previous export file read back in |
| Output | Live hosted feature layer | CSV + GeoJSON/FGDB (shapefile optional) |
| Clearing / expiry | Continuous | Applied at each run |
| Review | Queue in app/dashboard | Rows flagged `pending_review` in export |
| Network impact | ArcPy Network Analyst (or any solver) | QGIS / networkx / SAS (or ArcPy if available) |
| Hard dependency | ArcGIS Online/Enterprise | None |

---

## 2. End-state requirements (what consumers need)

### 2.1 Obstacle record: audited v0.2 [Proposed]

Audit 2026-10-13: each field from v0.1 was checked for **who can populate it**,
**whether a consumer actually needs it**, and **whether it can be derived instead
of stored**. Expect smoke tests to revise it further.

**Design changes from v0.1:**
- **Reports move to a related table** (1 obstacle → many reports), joined on
  `obstacle_id`. This removes every list field from the obstacle record, so the
  same schema works in an ArcGIS hosted layer (related table), a file
  geodatabase, CSV, or even a shapefile. [Proposed]
- **`review_state` merged into `status`.** They duplicated each other
  (`pending_review`/`rejected` already exist in the lifecycle). [Proposed]
- **`type` split into `type` + `cause`.** Imagery can see that a road is blocked but
  often not *why*; language reports can fill in the cause later. [Proposed]
- **`road_segment_id` / `snap_distance_m` demoted to network-step outputs.** Both
  ArcGIS Network Analyst (point barriers snap within a search tolerance and
  report `DistanceToNetworkInMeters`) and osmnx/networkx (nearest edge) snap
  points themselves, so the obstacle record doesn't need to. [Proposed]
- **`direction` deferred, default = both.** No contact layer can reliably produce it.
  It maps to ArcGIS `CurbApproach` (0 = both directions) if added later. [Proposed]

*Scope note:* "Language" entries below describe how way-ahead layers would populate
a field. They're kept so the schema doesn't change when those layers arrive. The
hackathon build populates every field from vision only.

#### Core stored fields (MVP: 11 fields + geometry)

| Field | Type | Populated by | Feasibility | Needed by |
|---|---|---|---|---|
| `obstacle_id` | string (UUID) | Consolidation | Trivial | All (V1 upsert key, report join) |
| `type` | enum (§2.3) | Extraction → consolidation | Vision: coarse. Language: good | Map symbology, network, TTL lookup |
| `cause` | enum (§2.3), incl. `unknown` | Any layer; refined over time | Vision: often `unknown` | Map popup, review, safety flag |
| `passability` | enum: blocked / partial / passable / unknown | Type default, overridden by reports | Medium: defaults by type are feasible; exact partial-vs-blocked is hard | **Network** (the field it can't run without) |
| geometry | point, WGS84 (EPSG:4326) | Vision: georeferenced box/mask centroid. Language: geocoder | Vision: high. Language: medium | Map, network |
| `location_uncertainty_m` | float | Vision: raster georef error (constant per orthophoto, ~meters without GCPs). Language: by geocode match level (address ≈ 10 m, street ≈ 100 m, place ≈ 500 m) | Medium (heuristic) | Dedup/merge, review |
| `status` | enum (§3.1, incl. `pending_review`, `rejected`) | Lifecycle rules + reviewers | Trivial once rules exist | Map filter, network filter, review |
| `confidence` | float 0–1 | Consolidation formula (§3.2) | Medium: start simple, tune with smoke tests | Auto-publish vs review |
| `first_observed_at` | datetime UTC | Vision: image EXIF capture time. Language: stated time, else `reported_at` | Vision: high. Language: low | Lifecycle, audit |
| `last_confirmed_at` | datetime UTC | Latest supporting report | Trivial | Expiry |
| `updated_at` | datetime UTC | System (ArcGIS editor tracking can automate it in V1) | Trivial | Sync, audit |

#### Derived fields (computed, never entered by hand)

| Field | Derived from | Notes |
|---|---|---|
| `corroboration_count` | Count of distinct channels in related reports | Stored for map/export convenience |
| `source_channels` | Related reports, flattened text e.g. `vision;voice` | Text, not a list |
| `safety_critical` | Lookup on `type`/`cause` | e.g. `power_line_down` → true |
| `expires_at` | `last_confirmed_at` + type TTL | Makes expiry visible and auditable |
| `network_cost_factor` | Lookup on `passability` | e.g. partial → added cost or scaled cost; tunable |
| `description` | Template from type, cause, channels | e.g. "Road blocked (cause unknown), drone + radio, conf 0.84" |

#### Network-step outputs (null until network impact runs)

`road_segment_id`, `snap_distance_m`, `priority_score`, `impact_summary`,
optional `impact_added_minutes`, `impact_population_cut_off`, `impact_facilities_unreachable`.

#### Related table: reports (one row per incoming report)

`report_id`, `obstacle_id` (null until matched), `channel`
(vision / language / voice / structured), `source_id`, `received_at`,
`observed_at`, `type_guess`, `cause_guess`, `passability_guess`,
geometry + `location_uncertainty_m` (or `place_text` if not yet geocoded),
`extraction_confidence`, `evidence_ref`, `model_or_parser_version`.
*This is the draft of §4.2, the contract every contact layer converts to.*

### 2.2 Network impact: inputs & outputs [Proposed]

**Obstacle → barrier mapping (solver-agnostic):**

| Obstacle | ArcGIS Network Analyst | QGIS / networkx |
|---|---|---|
| Included if `status` ∈ {active, verified} | Load as point barriers | Filter rows |
| `passability = blocked` | `BarrierType` = Restriction (0) | Remove nearest edge |
| `passability = partial` | Point: Added Cost (2) via `Attr_[Cost]`; line/polygon: Scaled Cost (1) | Multiply edge weight by `network_cost_factor` |
| Location | Snaps within search tolerance; outputs `DistanceToNetworkInMeters` | Nearest edge (osmnx) |
| Direction | `CurbApproach` = 0 (either side) by default | Both edge directions |

Verify `Attr_[Cost]` support for the specific ArcGIS solver used (route,
closest facility, OD cost matrix), since support varies by solver. [Open]

**External reference data (not from contact layers; must be sourced separately):** [Open]
- Road network with travel cost (OSM via osmnx, county centerlines, or an ArcGIS network dataset)
- Critical facilities: hospitals, fire/EMS, shelters, EOC
- Demand: population (census blocks) or key destinations

**Method:** baseline solve → apply barriers one obstacle at a time → re-solve → difference
→ write the network-step outputs above.

#### Implementation in SAS (2026-10-23) [Proposed: parameters to confirm, status.md decision 2]

| Step | Where | What |
|---|---|---|
| 1. Network + facilities | `network/build_network.py` (laptop, osmnx) | OSM drive network (largest strongly connected component), travel time from speed limits; hospitals + fire/EMS snapped to the nearest node (≤ 300 m) → `nodes.csv`, `links.csv` (directed, `seg_id` shared by both directions), `facilities.csv` |
| 2. Obstacles | `network/snap_obstacles.py` | Any obstacles CSV in the export schema → nearest segment (`road_segment_id`, `snap_distance_m`); included = `active`/`verified` within 25 m; blocked → segment closed, partial → travel time × `network_cost_factor` |
| 3. Impact + clearing order | `network/network_impact.sas` (CAS `optNetwork.shortestPath`, by-group) | Response time = shortest path from the nearest facility (super-source) to every intersection; unreachable = 30 min penalty. Scenarios: base, all, each obstacle alone (`priority_score` = 0–100 of isolated impact), then **greedy clearing**: each round clears the obstacle that lowers total cost most (`clearing_rank`, `clearing_benefit_min`) |
| Outputs | CAS `Public` (promoted + `.sashdat`) | `KL_NET_RESULTS` (obstacles + `priority_score`, `clearing_rank`, `isolated_added_min`, `isolated_cut_off`, `impact_summary`), `KL_NET_RECOVERY` (mean response and cut-off intersections after each clearing step) |

Demo run (simulated obstacles, Panama City, FL): 1,664 intersections, 9 facilities, 7 included obstacles
(1 pending_review correctly excluded). All blocked: mean response 2.457 → 2.472 min, no intersection cut off;
clearing order puts two obstacles (11.9 and 9.3 intersection-minutes) far above the rest.
CASL notes: `action result=x / ...`; `datastep.runCode` without input needs `single='YES'` (else one copy per
thread); FedSQL has no `IN (subquery)`; an empty `{}` is a list, not a dictionary.

### 2.3 Obstacle type vocabulary: draft v0.2 [Proposed]

Built from the two open UAV disaster datasets (verified 2026-10-13), with gaps
filled for non-imagery layers.

**Source class lists:**

| RescueNet (Hurricane Michael, 4,494 imgs, 3000×4000) | FloodNet (Hurricane Harvey, 2,343 imgs) |
|---|---|
| 0 Background (*debris and sand merged in here*) | 1 Background |
| 1 Water | 2 Building Flooded |
| 2–5 Building: No / Minor / Major Damage / Total Destruction | 3 Building Non-Flooded |
| 6 Vehicle | 4 Road Flooded |
| 7 Road-Clear | 5 Road Non-Flooded |
| 8 **Road-Blocked** (debris *or* flood) | 6 Water · 7 Tree · 8 Vehicle · 9 Pool · 10 Grass |
| 9 Tree · 10 Pool | |

Both are **pixel-mask segmentation** datasets (no bounding boxes) from DJI
Mavic Pro drones. FloodNet is CDLA-Permissive 1.0. RescueNet's article is
CC BY 4.0, but its dataset license isn't stated in the article, so check it on Figshare. [Open]

**Proposed vocabulary:**

| `type` | `cause` values | Default passability | Safety-critical | Vision source class | Other layers | Hackathon build |
|---|---|---|---|---|---|---|
| `road_blocked` | `debris`, `tree`, `flood`, `vehicle`, `structure`, `power_line`, `unknown` | blocked | if `cause = power_line` | RescueNet 8 → `cause = unknown` | Language/voice refine cause | **Yes** (cause = `unknown`) |
| `road_flooded` | `flood` | blocked | no (see note) | FloodNet 4 | Gauges, 911 | **Yes** if flooding in scope |
| `road_damaged` | `washout`, `collapse`, `sinkhole`, `unknown` | blocked | yes | none in either dataset | Language, 511 | Way ahead |
| `vehicle_on_road` | `disabled`, `abandoned`, `unknown` | partial | no | RescueNet 6 / FloodNet 8, only if it overlaps a road | 911/CAD | **Yes** |
| `structure_on_road` | `collapse`, `debris` | blocked | yes | RescueNet 5 (total destruction) adjacent to road | Language | Optional |
| `hazard_power_line` | `power_line` | blocked | **yes, never auto-cleared** | none | Utility feeds, 911, language | Way ahead |
| `other` | free text in description | unknown | review | none | Any | Reserved |

All types stay in the vocabulary so the schema is stable; the hackathon build
only *produces* the ones marked Yes.

Notes:
- `road_flooded` vs `road_blocked/flood`: FloodNet can tell flooding apart, RescueNet can't.
  Keep both until the theme confirms whether flooding is in scope. [Open]
- **Context classes, not obstacles:** Road-Clear / Road Non-Flooded are useful as
  *negative evidence* for clearing (§3.1). Building damage is context for review.
- **Power lines, road damage and sinkholes don't appear in any imagery dataset.** Those
  types depend on the language, voice and structured layers.

---

## 3. Consolidation logic

### 3.1 Lifecycle [Proposed]

```
reported ─► pending_review ─► verified ─► active ─► cleared
    │              │                         │
    └──► rejected ◄┘                         └──► expired (no reconfirmation within type TTL)
```

- **Clearing evidence:** explicit "cleared" report, reviewer/field-crew action,
  structured feed closure, or **negative evidence** (a later imagery pass over
  the location with no detection).
- `safety_critical` obstacles are never auto-cleared or auto-expired; they need a human.
- `expired` ≠ `cleared`: expired means "no recent confirmation", and should be
  visible to reviewers.
- *Hackathon build:* clearing comes from negative evidence on a re-flight and
  from reviewer action. Clearing via reports or feeds is way ahead.

### 3.2 Confidence [Proposed]

`confidence = f(extraction score, source reliability, corroboration, recency decay)`

| Threshold band | Action |
|---|---|
| High | Auto-publish as `active` (unless `safety_critical` → review) |
| Middle | `pending_review` |
| Low | Hold as `reported`; not shown on map; may merge later |

Reviewer outcomes update **source reliability** (spam defense) and become
labeled training data. [Proposed]

*Hackathon build:* confidence = model score, raised by repeat detections across
flights and decayed by age. Source reliability and cross-channel weighting are way ahead.

### 3.3 Matching / dedup [Proposed]

A new report merges into an existing obstacle when the **distance is within the
combined location uncertainty**, the **types are compatible**, and the **time
windows overlap**. Corroboration from a *different* channel weighs more than
repeats from the same channel. Otherwise it creates a new obstacle.

### 3.4 Implementation (`pipeline/consolidate.py`, 2026-10-17) [Proposed: parameters to tune with the team]

V2 snapshot semantics (P3): each run reads `state.gpkg`, applies new evidence, writes the new state atomically.

| Step | Implemented rule (hackathon build) |
|---|---|
| Inputs | V-4 batches (`report_points`, `report_footprints`, **`coverage`** = surveyed footprint, now written by V-4); optional reviewer decisions CSV (`obstacle_id, decision, reviewer, decided_at, note`; decisions `verify`, `reject`, `clear`, `reopen`) |
| 1. Decisions first | Human authority: verify → `active`, reject → `rejected`, clear → `cleared`, reopen → `pending_review`. *Simplification:* `verified` is folded into `active` (a verified obstacle is published) |
| 2. Matching (§3.3) | Open obstacle (`reported`, `pending_review`, `verified`, `active`), same or compatible type (road_blocked ↔ road_flooded), observed within the type TTL of its last confirmation, **footprints within the combined location uncertainty** (e.g. 3 m + 3 m). Nearby fragments from one flight merge into one obstacle |
| Footprint | **Union of the obstacle's footprints from its most recent pass** (a new flight replaces the extent; fragments in one flight add up) |
| 3. Confidence (§3.2) | Noisy-OR of supporting reports' confidences, each decayed by age with a per-type half-life: 1 − Π(1 − cᵢ·0.5^(ageᵢ/half-life)). Repeat sightings raise it; time lowers it |
| 4. Bands | **≥ 0.95 → `active` (auto-publish)** unless safety-critical; **≥ 0.50 → `pending_review`**; else `reported` (held, not on the map). One vision sighting (~0.6–0.9) → review (P15); a confirming re-flight → active. Reviewer-decided obstacles keep their decision |
| 5. Negative evidence | Open obstacle with ≥ 80% of its footprint inside a **later** flight's coverage and no matching report → `cleared` (after `--clear-after` passes, default 1). **Safety-critical → `pending_review` instead** (a human must clear) |
| 6. Expiry | No reconfirmation within the type TTL → `expired` (**never for safety-critical**, which go to review) |
| Type rules (§2.3) | TTL h / half-life h / safety: road_blocked 72/48/no · road_flooded 48/24/no · vehicle_on_road 12/6/no (cost factor 3) · road_damaged, structure_on_road, hazard_power_line: no TTL / 168 / **yes** · other 24/12/no |
| Outputs | `state.gpkg`: `obstacles` (points), `obstacle_footprints`, `reports` (all, with `obstacle_id`), `coverage` (all flights), `events` (audit trail). `exports/`: **`eoc_active`** (what the EOC map shows) and **`review_queue`** (sorted by `priority_score` then confidence) as GeoJSON / shapefile (≤ 10-char aliases) / CSV, plus `run_summary.json` |

**Lifecycle scenario test (`pipeline/tests/scenario_lifecycle.py`; synthetic coordinates, simulated times):**

| Run | Evidence | Result |
|---|---|---|
| Oct 10 15:00 | Flight A: site 1 (RescueNet 12280), site 2 (11358) | 3 obstacles → `pending_review`; site 2's blockage + adjacent 44 m² fragment merged → one 1,211 m² obstacle (conf 0.94) |
| Oct 10 21:00 | Flight B re-flies site 1; reviewer verifies site 2 RB, rejects a parked vehicle | Site 1 conf 0.87 → **0.97 → auto-publish `active`**; site 2 `active` (reviewer); vehicle `rejected` |
| Oct 11 21:00 | Flight C over site 1, now clean (16088) | Site 1 **`cleared` (negative evidence)**; new vehicle → review |
| Oct 14 15:00 | No new flights | Site 2 RB **`expired`** (72 h), vehicle `expired` (12 h). 18 audit events |

Bug found and fixed by the test: a merge replaced the obstacle footprint with the latest *fragment* (a 1,166 m²
blockage collapsed to 44 m²); footprints are now the union of the latest pass.
**Not yet exercised:** safety-critical paths (no safety-critical type comes from vision), `clear`/`reopen`
decisions, cross-channel corroboration (way ahead). **Open:** tune bands, TTLs and half-lives with the team.

---

## 4. Contact layers

### 4.1 Layers [Proposed]

| Layer | Inputs | Extraction | Scope |
|---|---|---|---|
| **Vision** | Drone photos → ODM orthophoto | Segmentation/detection (ONNX, ESP) | **Build** (§4.3) |
| Vision, other sources | Satellite, traffic cams, citizen photos | Same models, different georeferencing | Way ahead |
| **Language** | Email, SMS, 311 forms, social media | Text extraction + geocoding | Way ahead (§4.4) |
| **Voice** | Radio, 911/phone calls | Speech-to-text → language layer | Way ahead (§4.4) |
| **Structured feeds** | 911/CAD, DOT 511/WZDx, Waze for Cities, sensors, NWS | Field mapping | Way ahead (§4.4) |

### 4.2 Report record (what every layer converts to) [Proposed]

Drafted in §2.1 under "Related table: reports". Each layer doc must show how its
raw input maps to those fields.

### 4.3 Vision layer step contracts (detail in `cv_recommendations.md`)

| # | Step | Platform | Fallback | Output | Status |
|---|---|---|---|---|---|
| V-1 | Photogrammetry | ODM (Docker) | n/a | GeoTIFF + `raster_contract.json` | **Done**, smoke-tested |
| V-2 | Tiling | Python/GDAL | n/a | 640×640 BGR tiles + `tile_manifest.csv` | **Done** (`cv/tile_orthophoto.py`) |
| V-3 | Detection / segmentation | SAS ESP (ONNX) | onnxruntime | `detections.csv` (boxes or mask blobs; see note) | **Fallback done**: boxes (`cv/score_tiles.py`, COCO model fails 0/6) and segmentation (`cv/score_tiles_seg.py`, RescueNet SegFormer **5/6 cars at 2 cm, 0 false Road-Blocked**); ESP pending |
| V-4 | **Mask → features (redesigned, P17)** | ArcPy (`RasterToPolygon`; `cv/arcpy_mask_to_features.py`, **untested**) | **`cv/mask_to_features.py` (tested)** | Report records (§4.2) as points + footprint polygons | **Done (Python), 2026-10-17**; ArcPy edition awaiting a test on the team VM |

Smoke test results (2026-10-13): `cv_recommendations.md` → Results.

**Tile size = the model's fixed input size** (640 for the YOLO example, 1024 for the
RescueNet SegFormer). Overlap ≈ 20–25% of tile size.

**tile_manifest.csv:** `tile_id` (= ESP event `id`), `source_raster_id`,
`x_off`, `y_off`, `width`, `height`, `valid_fraction`

**detections.csv:** `tile_id`, `det_idx`, `label`, `class_id`, `score`,
`x`, `y`, `w`, `h` (tile-local px, top-left origin), `model_name`,
`model_version`, `scored_at`

Full-raster pixel = (`x_off + x`, `y_off + y`), then apply the GeoTIFF geotransform.

**V-4 redesign for segmentation (P17, 2026-10-17).** The original V-4 ("ArcPy conversion layer") existed to
combine *box* pixel coordinates with the GeoTIFF's georeferencing, because a box detector outputs only
tile-pixel rectangles. With segmentation that bookkeeping shrinks: the stitched class map (`classmap.tif`) is
itself a georeferenced GeoTIFF (same CRS + transform as the orthophoto; verified on Brighton). The geography
does **not** travel inside per-tile masks, though (in ESP an event carries only `id` + image), so V-4 remains a
real step, now a **raster → vector** conversion:

1. **Georeference:** tile masks + `tile_manifest.csv` → stitched, georeferenced class map (or per-blob geotransform).
2. **Vectorize:** each Road-Blocked / Vehicle blob → **footprint polygon** and/or **centroid point**
   (ArcPy `RasterToPolygon`, or `rasterio.features.shapes` as the Python fallback). This keeps ArcPy in the
   pipeline doing what it's best at.
3. **Attribute:** attach the report-record fields (§2.1: type, cause, passability, confidence, location
   uncertainty, observed_at, source, evidence_ref, model version).
4. **Filter:** drop blobs not on a drivable road (road-centerline filter, P11).
5. **Write** in the agreed storage format (open, see §7).

**V-4 implementation (2026-10-17).** `score_tiles_seg.py` now also writes `confidence.tif` (max softmax × 250,
georeferenced like `classmap.tif`). `cv/mask_to_features.py`:
- Blobs on the **full stitched raster** (no tile-seam duplicates); min footprint Road-Blocked 4 m², Vehicle 2 m².
- Footprint polygon (`rasterio.features.shapes`, simplified 1.5 px) + interior point (`representative_point`).
- §2.1 report fields: report_id, channel, source_id, received_at, observed_at (ODM capture time), type/cause/
  passability guess, location_uncertainty_m (max(ODM ce90, 3 m)), extraction_confidence (mean pixel confidence),
  evidence_ref (classmap pixel window), model_or_parser_version (model folder, baked threshold, ONNX SHA-256);
  plus class_label, footprint_area_m2, on_road, road_filter, road_dist_m, map_x/map_y/map_crs, lat/lon.
- **Road filter (P11):** `--roads <file>` or `--osm` (all OpenStreetMap `highway` ways; drivable types kept;
  **`service=parking_aisle`, footways, paths, cycleways excluded**; cached as `roads_osm.gpkg`), keep within 5 m.
  Fallback without centrelines: Road-Blocked blobs kept (they *are* road by the model's labelling); other classes
  need ≥ 50% road in a ring around them. The method used is recorded per feature.
- **Storage (proposed, P17 open item):** `obstacles.gpkg` (WGS84) layers `report_points`, `report_footprints`,
  `filtered_out` (audit trail of dropped candidates); exports `shapefile/*.shp` (fields renamed via
  `field_aliases.csv`, ≤ 10 chars), `report_points.csv` (lat/lon), `*.geojson`. Empty layers are still written
  with full schema ("no obstacles" is an explicit result).
- ArcPy edition `cv/arcpy_mask_to_features.py` (same schema, file geodatabase output; **untested**). Known
  difference: its shapefile export uses ArcGIS's automatic 10-character truncation, not `field_aliases.csv`.

**V-4 tests (2026-10-17):**

| Test | Result |
|---|---|
| Brighton 2 cm orthophoto, champion model, `--osm` | 13 drivable OSM ways; **6 vehicle candidates, all 11–45 m from drivable roads → correctly filtered out** as parked (in `filtered_out`); 0 obstacles; all outputs (GPKG, SHP, CSV, GeoJSON) written, valid when empty |
| Brighton, mask fallback | 3 of 6 vehicles kept: confirms the fallback can't tell lots from roads |
| RescueNet test 12280 with synthetic georeferencing (`cv/tests/make_synthetic_georef.py`) | 1 Road-Blocked polygon, real; **found 2/2 labelled blockages; footprint vs label IoU 0.92** |
| RescueNet test 11358, synthetic georef (baseline IoU on this image: 0.05) | Found the labelled blockage (IoU 0.69) + 1 small false polygon (44 m²); 1 vehicle kept, 1 dropped |
| Bug found and fixed by the test | Fallback ring test dropped every Road-Blocked blob (a blocked road's surroundings aren't road) |

**Note:** the target model form is semantic segmentation + blob splitting (P9). A
mask blob is written in the same `detections.csv` shape: its bounding box goes in
`x, y, w, h`, plus optional `centroid_x`, `centroid_y`, `area_px`. That way
V-4 and everything downstream are identical for both model forms.

#### Ingest routing: two lanes, one GeoTIFF contract (P22) [Proposed, 2026-10-26]

| Input | Lane | Checks → outcome |
|---|---|---|
| GeoTIFF with CRS + geotransform | Already georeferenced | Contract validation (`validate_geotiff.py`) → tiling |
| Folder of overlapping photos, `keylucent ingest --survey` | Survey (ODM) | Orthophoto at ~2 cm → contract validation |
| Single photo, `keylucent ingest --frame` | Fast (direct georeferencing) | Needs altitude + focal length + sensor size (else **reject**: no GSD); gimbal within ~5–10° of nadir (else **reject**: oblique unsupported); GPS (else **reject** unless `--simulated-origin`) |

Auto-detect by input type is the default; the operator can force a lane. One flight can use both lanes.
**Fast-lane output:** a **new north-up GeoTIFF** (image rotated by yaw and resampled; the pipeline assumes no
rotation), original JPEG kept unchanged as evidence. Provenance in tags/sidecar: lane, source file + SHA-256,
GSD, estimated location error (GPS class + altitude/tilt) → becomes `location_uncertainty_m` for consolidation.
Not a JPEG with extra EXIF (GIS tools don't place images from camera GPS) and not JPEG + world file (second
format for the tiler).

### 4.4 Way ahead: other contact layers [Way ahead]

Each converts to the same report record (§2.1) with its own `channel` value.
This is what we'd say in the pitch, and where to start if we reach the stretch goal.

| Layer | Converts to a report by | Hardest part | SAS fit (verified installed, §5.1) |
|---|---|---|---|
| Language | Extracting type, cause, place, time from text | Geocoding vague place descriptions | Text mining / parsing / rule scoring |
| Voice | Transcribing, then the language path | Noisy audio; observation vs. report time lag | ESP Whisper ONNX example; CAS audio |
| Structured feeds | Mapping fields 1:1 | Getting access to feeds | Plain data ingest (CAS / PROC HTTP) |
| Other imagery | Same CV models | Different georeferencing (satellite, oblique cams) | Same as vision |

Easiest stretch candidate: **structured feeds**. They need no AI extraction, and
they're the main source of "cleared" signals.

---

## 5. Platform-exclusive outputs

| Output | Exclusive to | Substitutable? | Notes |
|---|---|---|---|
| Live operational layer for EOC/local gov | ArcGIS Online/Enterprise | **No** (V1 only) | V2 removes this dependency |
| ArcPy conversion | ArcGIS Pro | Logic yes (GDAL); **no if judged on ArcPy use** | Keep math in plain Python, thin ArcPy wrapper |
| Network impact | None | **Yes**: Network Analyst / QGIS / networkx / SAS | Softer limit than first assumed |
| Real-time stream scoring | SAS ESP | Output yes; **no for "real-time streaming" story** | onnxruntime batch yields identical `detections.csv` |
| CAS tables | SAS Viya | Yes | CSV/Parquet |
| Grafana live CV dashboard | ESP + Grafana plugins | Partial | |

### 5.1 SAS Viya tenant capabilities (verified 2026-10-13 via SAS MCP)

Tenant: the hackathon's SAS Viya environment (address removed, deleted after the event) · **Access window: 2 pm – 2 am local daily** (12 h per team;
HTTP 502 outside it) · MCP: sas-mcp-server 1.18.0, stdio mode
(installed locally, not in this repo). The server **auto-refreshes** the hourly access
token using the cached refresh token. Only if that fails (refresh token expired or revoked): re-run
`uv run --no-sync sas-mcp-login` in that folder, sign in, paste the code into the terminal.

| Area | Available | Relevance |
|---|---|---|
| CAS | 1 server (`cas-shared-default`), **2 workers**, 158 action sets installed | Data store + analytics |
| Caslibs | `CASUSER(...)` (personal), `Public` (shared, writeable), `Models`, `ModelPerformanceData`, `Formats`, `Samples` | `Public` = shared team data; `CASUSER` = personal scratch |
| Compute contexts | SAS Studio, Job Execution, Data Mining, Model Manager, Intelligent Decisioning, Visual Forecasting, + service contexts | Model mgmt + decisioning licensed |
| `deepLearn`, `deepNeural` | Installed | CV training (DLPy UNet/YOLO) → P9 |
| `image`, `bioMedImage` | Installed | Image loading/preprocessing in CAS |
| `audio` | Installed | Voice layer (way ahead) |
| `textMining`, `textParse`, `textRuleScore`, `sentimentAnalysis` | Installed | Language layer (way ahead) |
| `network`, `networkOptimization` | Installed | **Network impact (§2.2)** can run in SAS |
| `astore`, `modelPublishing` | Installed | Publish trained models for scoring |
| PROC PYTHON (compute) | **Yes**: Python 3.12.12 on Linux (Azure-hosted); `requests`, `numpy`, `pandas`, `swat`, `onnxruntime`, `geopandas` present; **no `dlpy`, no `arcgis`** | Consolidation / conversion logic and onnxruntime scoring can run inside SAS |
| Outbound HTTPS | **Yes**: arcgis.com REST reachable (HTTP 200) | V1 publish to an ArcGIS hosted layer from SAS via REST (`applyEdits`) without the `arcgis` package |
| Shell / Docker (`XCMD`) | **No** (`NOXCMD`) | ODM can't run in SAS; stays local or on an external VM |
| General-purpose VM | **No**: managed Viya tenant, not IaaS | V1 "persistent server" = ESP project (always-on) + scheduled SAS jobs |
| ESP | Not reachable via MCP (no ESP tools) | Managed in ESP Studio |
| GPU for CAS training | **Unknown** | Check before planning Viya CV training |
| Model Manager | **Yes**: app up, repositories `Public` + `DMRepository`; **stores ONNX files** (round-trip verified 2026-10-13; 55 MB champion verified 2026-10-23); custom properties stored. Setting a champion requires project output variables that are a subset of the model's outputs | Model registry + champion/challenger (D11, D21) |
| Publishing destinations | Only `maslocal` (MAS); **no ESP destination** | ESP deployment = manual import in ESP Studio |
| Visual Analytics | **Yes**: app + reports service up; reports can be built via SAS MCP (`create_report`, `apply_report_operations`, `export_report` PNG/PDF). Limits: controls/filters can't be wired via API; one text object per report | Before/after report (D11, D21) |

**Feasibility probes (2026-10-23):**

| Probe | Result | Consequence |
|---|---|---|
| PROC PYTHON packages | geopandas 1.2.0, shapely 2.1.2, pyogrio 0.13.0, pyproj 3.8.0, pandas 3.0.6, numpy 2.5.3, onnxruntime 1.30.0, PIL 12.3, swat 1.18.1. Missing: fiona, rasterio, osmnx, cv2 | `pipeline/consolidate.py` (geopandas/pandas/shapely only) **can run in SAS unchanged** |
| `pip install --target /tmp/...` | **Works** (rasterio 1.5.2 + opencv-headless 5.0 in 7 s); `/tmp` is per compute session, so reinstall each job | V-4 conversion (`mask_to_features.py`) can also run in SAS; osmnx likewise installable |
| CSV → CAS → promote to `Public` | **Works** (DATA step to CAS + `proc casutil promote`); note `caslib _all_ assign;` first | Central obstacle CSV package → shared CAS table for VA / network optimization / ESP |
| Tile in a CAS row | **Works**: 1024² JPEG as base64 `varchar` (1.25 MB) with georef columns on the same row, loaded by `proc casutil load file=` (`importoptions=(filetype='csv' varchars=true)`). DATA step strings cap at 32 KB, so not via DATA step | Self-describing tile table is feasible as the ESP feed; ESP decodes base64 → blob (to verify in ESP) |
| File handoff compute → CAS | CAS caslib folders (`/cas/data/caslibs/...`) **not visible** from compute; compute home `/export/viya/homes/<user>` is | Get data into CAS via `casutil load file=` uploads (or CAS REST from the laptop), not by writing files into caslib paths |
| `image` action set | Loads; `dlJoin` not permitted | Alternative tile path (`image.loadImages` into a binary column) only if files sit in a caslib path |

**ESP feed table `Public.KL_TILES` [Proposed, built 2026-10-23: `sas/upload_tiles.py`]:** one row per tile,
appended per upload batch from the operator laptop (staging upload → CAS append → byte-identical check).

| Column | Meaning |
|---|---|
| `tile_id` | `<source_raster_id>/<tile index>`, unique |
| `batch_id`, `ingested_at` | Upload batch (ESP can pick up new batches by these) |
| `source_raster_id`, `observed_at` | Orthophoto / flight and flight time |
| `crs`, `ulx`, `uly`, `px_size_x`, `px_size_y` | Georef: `map_x = ulx + col·px_size_x`, `map_y = uly + row·px_size_y` (north-up) |
| `tile_size`, `width`, `height`, `valid_fraction` | Tile is `tile_size`² (zero-padded); width/height = real content |
| `center_lon`, `center_lat` | WGS84 tile centre (maps / sanity checks) |
| `image_format`, `image_sha256`, `image_b64` | Tile file (PNG default, identical to local scoring input) as base64; ESP decodes to a blob |

CAS REST from the laptop needs **no cookies** on bearer-token calls (gateway cookie → 403).

---

## 6. Decision log

| ID | Date | Decision | Status |
|---|---|---|---|
| D1 | 2026-10-13 | Standardized data contract between every stage | Decided |
| D2 | 2026-10-13 | ArcGIS is the end-user target platform | Decided |
| D3 | 2026-10-13 | Use SAS Viya where practical; keep local fallbacks | Decided |
| D4 | 2026-10-13 | Two versions: V1 persistent ArcGIS feed, V2 snapshot export | Decided |
| D5 | 2026-10-13 | Network impact runs after consolidation, solver chosen by availability | Decided |
| D6 | 2026-10-13 | Work backwards: workflows → end-state contract → layer contracts → layers one at a time | Decided |
| D7 | 2026-10-13 | Drone imagery is the first contact layer | Decided |
| D8 | 2026-10-13 | ODM orthophoto must pass GeoTIFF contract before CV | Decided |
| D9 | 2026-10-13 | Scope: build only the drone/photogrammetry lane; design shared formats for all contact layers; others are way ahead (stretch if time allows). Agreed with team + mentor | Decided |
| P1 | 2026-10-13 | Layers emit *reports*; consolidation produces *obstacles* | Proposed |
| P2 | 2026-10-13 | Four contact layers (adds structured feeds); voice routes through language | Proposed |
| P3 | 2026-10-13 | V2 reads previous export back in as state | Proposed |
| P4 | 2026-10-13 | Lifecycle with expiry + negative evidence; safety-critical never auto-cleared | Proposed |
| P5 | 2026-10-13 | Review queue ordered by network-impact priority | Proposed |
| P6 | 2026-10-13 | Obstacle record v0.2: reports in related table, no list fields, `review_state` merged into `status` | Proposed |
| P7 | 2026-10-13 | `type` + `cause` split; vocabulary v0.2 seeded from RescueNet/FloodNet | Proposed |
| P8 | 2026-10-13 | Snapping done by the network solver, not stored on the obstacle; `direction` deferred (default both) | Proposed |
| P9 | 2026-10-13 | Vision target = semantic segmentation + blob splitting (not instance seg); box detection as fallback; both emit same `detections.csv` | Proposed |
| P10 | 2026-10-13 | Voice layer candidate: ESP Whisper ONNX example | Way ahead (per D9) |
| P12 | 2026-10-13 | Stock COCO YOLOv7-tiny rejected for production use (0/6 cars on nadir imagery at 5 cm and 2 cm); kept only as a plumbing test model | Proposed (smoke-test evidence) |
| P11 | 2026-10-13 | V-4 adds a road filter before assigning road obstacle types. Segmentation test showed the mask alone can't separate parking lots from through-roads, so use road centerlines (e.g. OSM) | Proposed |
| P13 | 2026-10-13 | RescueNet SegFormer (ONNX, 1024²) is the working candidate model for V-3 (5/6 cars at 2 cm, 0 false Road-Blocked); license must be confirmed before submission | Proposed (smoke-test evidence) |
| P14 | 2026-10-13 | Orthophotos for CV are built at ~2 cm/px (model found nothing at 5 cm) | Proposed (smoke-test evidence) |
| D11 | 2026-10-13 | Compute split (was P16): train/evaluate on local RTX 5070 Ti; SAS Model Manager for registry + champion/challenger, VA for before/after visuals, ESP for scoring; SAS-trained UNet as stretch challenger (`ml_plan.md`) | Decided |
| D12 | 2026-10-13 | Train SegFormer-B2 from NVIDIA's public pretrained weights, accepted under their non-commercial (research/evaluation) license because the project is currently non-commercial. **Revisit if commercial:** retrain from a permissively licensed base | Decided |
| D13 | 2026-10-13 | ESP deployment by manual import in ESP Studio (tenant has no ESP publishing destination) | Decided |
| D14 | 2026-10-14 | Training: start from NVIDIA Cityscapes-1024 SegFormer-B2; Road-Blocked loss penalty 3×; ≤ 8 h GPU time per run, run in pausable/resumable sessions whenever the GPU is free (`ml_plan.md` Phase 4) | Decided |
| D15 | 2026-10-14 | Penalty pilot (1×) showed the penalty only shifts decision bias, not learned quality; continue run 1 (3×) and remove over-flagging with a Road-Blocked threshold (logit offset folded into the ONNX) | Decided |
| D16 | 2026-10-14 | Amends D14 #12: no early stopping (patience 40), keep top 10 checkpoints; final checkpoint chosen by best **calibrated** Road-Blocked IoU on val, not raw IoU | Decided |
| P18 | 2026-10-17 | Consolidation implemented per §3 (`pipeline/consolidate.py`, §3.4): matching, noisy-OR confidence with decay, bands (0.95 / 0.50), negative evidence from V-4 coverage, TTL expiry, safety-critical never auto-closed, reviewer decisions CSV, audit trail, EOC/review exports. Parameters to tune with the team | Proposed |
| D20 | 2026-10-17 | Phase 5 complete: champion (B2 run 1b ep7, k=2, fp16 ONNX 55 MB) on test v1: blockages found 43/53 vs baseline 37/53, blocked-called-clear 8.7% vs 12.5%, RB IoU 0.501 vs 0.448 (n.s.); more false alarms on hard negatives (6/10 vs 2/10) → routed to review (P15). Champion goes forward to Model Manager / ESP | Decided (evidence) |
| P17 | 2026-10-17 | V-4 redesigned for segmentation: georeferenced mask → vector features (ArcPy `RasterToPolygon` / rasterio) → report-record attributes → road filter → storage; replaces the box-based "ArcPy conversion layer" of the original spec | Proposed (team concept agreed; storage format open) |
| D19 | 2026-10-15 | B3 (0.337) did not beat B2 run 1b (0.361; difference not significant) → model size is not the bottleneck. Champion = B2 run 1b epoch 7 with Road-Blocked threshold k=2; B3 kept as challenger record only | Decided (evidence; per agreed rule) |
| D18 | 2026-10-15 | Paired bootstrap: run 1b vs baseline −0.031 [−0.062, −0.004] (real gap). Train SegFormer-B3 (64M) from Cityscapes with the balanced/hard-negative recipe, 28 epochs, full-val selection, 10 h budget; then paired comparisons vs baseline and run 1b | Decided |
| D17 | 2026-10-15 | Run 1 failed the full-val gate (RB IoU 0.343–0.356 vs 0.392; false alarms 20–25% of clean scenes vs 14%). Run 1b: fine-tune from run 1 epoch 39 with hard-negative + vehicle crops, penalty 1×, LR 1/5, 12 epochs; per-epoch validation and selection on **full val** (real class balance) | Decided |
| D21 | 2026-10-23 | Phase 6 complete: Model Manager project "KeyLucent - Road Blockage Segmentation" (champion B2 run1b ep7 with ONNX, challenger B3, baseline record; metrics + lineage properties) and VA report "KeyLucent - Model before vs after" from CAS `Public` tables (`ml_plan.md` Phase 6) | Decided (done) |
| D22 | 2026-10-23 | **CSV is the central interchange format** after consolidation and before any GIS: obstacles / reports / events with WGS84 lat/lon + `footprint_wkt`; GPKG/GeoJSON/SHP are derived exports | Decided (team, 2026-10-23) |
| D23 | 2026-10-23 | **GIS-agnostic, modular delivery:** every stage testable without ArcGIS (QGIS / VA); ArcGIS optional; no dependency on Network Analyst or a live ArcGIS server | Decided (team, 2026-10-23) |
| P19 | 2026-10-23 | Network impact runs in SAS `optNetwork` on an OSM network: priority score from isolated impact + greedy clearing order (§2.2 implementation) | Proposed (built; parameters pending) |
| P20 | 2026-10-23 | Demo area Panama City, FL (Hurricane Michael, matching RescueNet); all demo locations labelled simulated | Proposed (status.md decision 1) |
| P21 | 2026-10-23 | Ingestion: operator laptop runs ODM + tiling, uploads self-describing tiles to CAS `Public.KL_TILES`; ESP reads from CAS | Proposed (built to CAS; ESP side in progress) |
| D24 | 2026-10-26 | Demo area **Panama City, FL** for every simulated layer (supersedes P20) | Decided (team) |
| P22 | 2026-10-26 | **Two input lanes, one contract:** the pipeline needs a north-up georeferenced raster (CRS + GSD), not specifically an orthophoto. Survey lane = ODM orthophoto (accurate, slow); fast lane = single frame direct-georeferenced from EXIF/XMP (GPS, relative altitude, gimbal, yaw, focal length; seconds, metres of error on consumer GPS) with larger `location_uncertainty_m`. **Evidence 2026-10-26:** RescueNet frames are single DJI Mavic Pro (FC220) frames with GPS stripped but XMP intact: relative altitude ~61 m, gimbal pitch -89.9° → GSD 1.99 cm/px from metadata, matching the 2 cm assumed by the synthetic fixture. The demo scenes are the fast lane with simulated location only | Proposed |
| P23 | 2026-10-26 | **Operator tool, no AI harness at runtime:** `keylucent` CLI; field mode runs fully offline (tile → score → extract → consolidate → CSV/QGIS); connected mode syncs to SAS Viya | Proposed |
| P15 | 2026-10-13 | Vision Road-Blocked detections enter as `pending_review` by default; auto-publish only above a confidence band set from evaluation (current model: 40% of blobs false, 36% of blockages missed) | Proposed (evaluation evidence) |

## 7. Open questions

- [x] Judging criteria and deadlines: SAS checklist + video guidelines read 2026-10-23 → `docs/hackathon_plan.md` (**SAS environment deleted Oct 30; videos + form + photo due Nov 2**)
- [ ] Theme onboarding: obstacle types in scope, required SAS components
- [ ] Final obstacle type vocabulary + per-type TTL / default passability / safety flag (§2.3)
- [ ] Confirm P9 by de-risk steps in `cv_recommendations.md` (segmentation ONNX in ESP; DLPy UNet → ONNX)
- [x] RescueNet dataset license: **CC0** on Figshare (2026-10-13)
- [ ] `rbh227/rescuenet-segformer` model license / provenance (no model card); retrain on RescueNet ourselves if unclear
- [x] Road-Blocked performance measured on 16 RescueNet test images (2026-10-13): pixel IoU 0.34, blob recall 9/14, blob precision 12/20, 1/4 clean controls falsely flagged. Details in `cv_recommendations.md` → Evaluation
- [ ] Model path decision: improve the borrowed model (filters + thresholds) vs fine-tune our own (Viya DLPy / PyTorch). Success bar = beat the evaluation baseline
- [ ] ESP throughput for the 257 MB SegFormer on CUDA (tiles/s), to size realistic survey areas
- [x] Source of road network, critical facilities, and demand data (§2.2): OSM drive network + OSM hospitals/fire/EMS; demand = intersections (2026-10-23). Curating facilities and population weighting are pending (status.md decision 2)
- [ ] V1 obstacle store: ArcGIS hosted layer alone, or a database (CAS / PostGIS) behind it?
- [ ] V2 required format: is shapefile mandatory, or are CSV + GeoJSON/FGDB acceptable?
- [ ] Test `cv/arcpy_mask_to_features.py` on the team VM (ArcGIS Pro + Spatial Analyst) and compare with the Python output
- [ ] **V-4 storage design (P17; implemented as a proposal 2026-10-17: GPKG + SHP/CSV/GeoJSON exports, points + footprints; team to confirm):** (a) geometry: obstacle **points** (as in §2.1)
  and/or **footprint polygons**, possibly two layers; (b) system of record: **GeoPackage or file geodatabase**,
  with shapefile/CSV as exports; (c) shapefile compatibility: §2.1 already has no list fields (P6); remaining
  work is ≤10-character field names (alias table) and ISO-text timestamps.
- [ ] SAS ESP version ≥ 2025.06? Does the source window accept encoded PNG/JPEG blobs?
- [x] Viya URL + MCP stdio login works (2026-10-13); capabilities in §5.1
- [ ] GPU available to CAS for deep learning training?
- [ ] Can hackathon users schedule SAS jobs (for the V1 sweep), and `pip install` packages (dlpy, arcgis) into PROC PYTHON?
- [ ] Where to store ArcGIS credentials for SAS jobs (not in code)
- [ ] ArcGIS licensing for the team: hackathon/Esri partner access? School or employer org? Else one 21-day Pro trial (needs business/gov email; 1 Professional Plus + 3 Viewer users, 400 credits). Pro is Windows-only; shared VM is possible but not preferred (see 2026-10-13 discussion)
- [ ] DLPy access path: local Python (SWAT → CAS) or PROC PYTHON in SAS Studio?
- [x] ESP compute: CUDA 4 GB VRAM + 2-core CPU (confirmed 2026-10-13)
