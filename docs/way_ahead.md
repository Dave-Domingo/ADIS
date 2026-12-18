# Way ahead for a fielded ADIS

> **Working document from the hackathon (October 2026).** Written by Claude under Dave Domingo's direction, as the team's working record during the event. Addresses and paths were removed, and the wording was edited for readability afterwards. Facts, numbers and decisions are unchanged. It records plans as they stood at the time, and some planned parts were never built. For example, scoring in SAS Event Stream Processing was planned and later replaced by a batch run. The [README](../README.md) describes the finished system.

Each section below says what the hackathon build does and what a fielded system would add.

## 1. Many people writing at once

EOC staff will want to add notes and comments to an obstacle, such as "crew en route", "called in by PD" or "bridge inspector requested". ADIS rewrites its outputs on every run. This section covers what happens when someone writes while a new flight is being published.

### What the build does now

There is one writer. People never write to the published table.

- **ADIS is the only writer** of the state (`state.gpkg`) and of the package QGIS reads. Every run takes one lock (`adis.lock`). An inbox flight, a reviewer's Apply and a reset therefore never write at the same time. A second run waits for the first.
- **People add rows and never edit.** The review panel writes each decision as one new row in `decisions/pending.csv`. A decision is verify, reject or correct, with the reviewer, the time and an optional note. The panel never touches the package.
- **A run takes the decision file whole.** At the start of a run, under the lock, ADIS moves `pending.csv` into `decisions/applied/` and applies every row in it. A decision made one second later starts a new `pending.csv` and goes into the next run. No decision is lost or half-applied, whichever comes first.
- **Every change is an event.** Consolidation records each status change, merge, correction and note in the `events` table, with who made it and when. This table is the audit trail.

### Edge cases

| Case | What happens |
|---|---|
| Reviewer decides while a flight is being published | The decision waits in the new `pending.csv` and is applied on the next run (the reviewer's Apply, or the next flight). |
| Reviewer verifies an obstacle the same flight just cleared | Both are events. Each run applies human decisions before machine evidence. A later flight can still clear the obstacle, and the trail shows it. |
| Two reviewers decide the same obstacle differently | Both rows are kept, and the later `decided_at` wins. A fielded build should flag the conflict for a supervisor instead. |
| Someone edits the package layer directly in QGIS | The edits are still read as decisions, but the next run rewrites the layer. The review panel exists to avoid this. |

### Fielded design

- **Comments and notes get their own table**, keyed by `obstacle_id`. It only takes new rows, each with an author and a time. ADIS never rewrites it, so a publish can't overwrite a comment. The GIS shows comments through a relate or join, and the review panel shows the thread.
- **Many EOC laptops share one record.** This is built for the laptop and SAS Viya (section 5). Each site keeps the same ledger and syncs ledger entries instead of tables. In the field, a database or hosted service could hold the ledger instead of files. Comments would become one more kind of entry.
- **Conflict rules are fixed in advance.** A human decision beats machine evidence. The newest human decision wins, and conflicting decisions go to a supervisor. Safety-critical types (structures, power lines, damage) never clear automatically.
- **Events fit a PACE plan.** Each event is a few hundred bytes, similar to one row of the obstacle CSV. Comments can travel over the same channels. This was not tested.

### ArcGIS equivalent

Untested. ArcGIS was not used.

- The package becomes a hosted feature layer with editor tracking switched on. Offline, it becomes a file geodatabase.
- Comments become a related table.
- The review list becomes an ArcGIS Pro task or a table view with edit actions.
- Field Maps and offline areas sync edits the same way. Edits are queued and replayed when the connection returns.
- ADIS keeps writing only its own layers.

## 2. One drop for the drone team

### Now (built)

The drone team has a folder with two lanes.

- `inbox\fast` takes single photos as they come off the aircraft. Each photo is placed from its own EXIF data (GPS, height, heading, focal length). It is scored and published in under a minute.
- `inbox\survey` takes a survey folder. ODM builds the orthophoto first, and the result then follows the same path.

Nobody at the EOC has to click anything. QGIS reloads by itself, and the review panel shows what the inbox is doing.

### Way ahead

- One drop for both lanes. ADIS would read the SD card, score every frame in the fast lane at once, and queue the overlapping set for photogrammetry. The survey result would then replace the fast-lane estimates.
- An upload page for phones and tablets, for teams without a laptop.
- A direct pull from the drone's controller or a cloud drone service when a link is available.

## 3. Fast-lane placement accuracy

### Now

A single photo is placed as if it looked straight down from its GPS position. Its footprint comes from the height and the 35 mm focal length. The gimbal heading turns it north-up. Its placement error is the GPS error plus any camera tilt.

### Way ahead

- Use the full camera model, the drone's tilt and an RTK position where available.
- Measure the fast-lane offset against a survey orthophoto. That comparison would give a location accuracy figure.

## 4. More sources into the same queue

Radio transcripts, text messages (911, 311, social media) and data feeds (DOT closures, utility outages) would enter as reports, each on its own channel. They would go through the same consolidation, review queue and clearing order. The exercise already uses one extra channel this way, called `simulated`.

## 5. SAS when connected, laptop when not

- **SAS Viya, when connected,** provides governed models (Model Manager), batch scoring (streaming through ESP was planned and not built), the network solve (optNetwork) and reporting (VA).
- **The laptop, when disconnected,** uses the same model file, the same consolidation rules and the same kind of network solve, in networkx. On the same nine obstacles, its clearing order matched SAS exactly.

### One record online and offline (built)

The single source of truth is the **ledger** (`pipeline/ledger.py`). The obstacle table and the CSV are both built from it.

- **What it holds.** Every input is recorded once and never changed. That covers each scored flight (a report batch), each set of reviewer decisions, and each consolidation run with its time and inputs.
- **The state is a replay.** The obstacle state, and everything published from it, comes from replaying consolidation over the ledger. That includes the map package and the CAS `KL_*` tables.
- **Every node gets the same answer.** Consolidation is deterministic. An obstacle's id comes from the report that first created it.
- **Offline, the laptop keeps recording** inbox flights, panel decisions and Apply runs.
- **When a link comes up,** `sas/sync_ledger.py` pulls `adis_ledger.zip` from My Folder and checks it. It then merges the two ledgers as a set union, so the order of syncs never matters. It replays the merged ledger and pushes it back. The next "ADIS process batch" run in SAS merges and replays the same ledger, so the CAS tables carry the laptop's flights and decisions. A flight the ledger already holds isn't scored again.
- **Late arrivals are replayed in time order.** Take a decision made offline at 22:15 that reaches the other node after its 22:30 flight. That node rebuilds its state from the ledger, with the decision in its correct place.
- **Two nodes may score the same flight.** The first copy recorded becomes the record on every node. A decision made against the other copy still lands. Decisions carry the obstacle's report ids and location, and they are matched by id first, then by reports, then by place (within 15 m).
- **Edits are detectable.** Every file is stored under its SHA-256 hash, and every entry is hashed and chained per node. `verify` names any edited file, edited entry or missing entry. A merge refuses a ledger that fails this check.
- **A rebuilt node is refused.** If a node's history differs from the copy already shared, the merge stops and reports it. Two histories are never mixed. The demo's reset rebuilds the laptop's day, which triggers this. To restart an exercise, `sync_ledger.py --restart` replaces this laptop's history in the shared copy and keeps what SAS recorded.

### Tests

- **In SAS Viya (2026-10-27).** SAS scored Flights A and B and started the shared ledger. The laptop then synced, pulling 5 entries and pushing 74. The next SAS run replayed 17 runs and reached the same 61 obstacles as the laptop, with the same ids, statuses and confidences. SAS published them to the CAS tables.
- **On the laptop.** Two nodes diverged, with an inbox flight on one and an earlier-timed reviewer decision on the other. They converged to identical obstacles, ids, statuses and confidences. A simulated SAS node also scored Flights A and B with its own ids. After the merge, nothing was double-counted, and the laptop's verify decision still applied.
