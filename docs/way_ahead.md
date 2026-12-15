# Way ahead: what the hackathon build leaves for a fielded ADIS

> **Working document from the hackathon (October 2026).** It is kept as written, apart from removed addresses and paths. It records plans as they stood at the time, and some planned parts were never built. For example, scoring in SAS Event Stream Processing was planned and later replaced by a batch run. The [README](../README.md) describes the finished system.

Material for segment 9 (way ahead + close) and for questions. Each item says what the demo does now and what a
fielded system would do.

## 1. Many people writing at once: decisions, comments, notes

**The question.** EOC staff will want to write to the obstacle table, not only read it: notes and comments on an
obstacle ("crew en route", "called in by PD", "bridge inspector requested"). ADIS rewrites its outputs on every run.
What happens when someone writes while a new flight is being published?

**What the demo does now (built).** There is one writer, and people never write the published table.
- **ADIS is the only writer** of the state (`state.gpkg`) and the package QGIS reads. Every run takes one lock
  (`adis.lock`): an inbox flight, a reviewer's Apply and a reset never write at the same time. A second run waits.
- **People append; they don't edit.** The review panel writes each decision (verify / reject / correct, with reviewer,
  time and an optional note) as one new row in `decisions/pending.csv`. It never touches the package.
- **A run takes the file whole.** At the start of a run, under the lock, ADIS moves `pending.csv` aside (kept in
  `decisions/applied/`) and applies every row in it. A decision made one second later starts a new `pending.csv` and
  goes into the next run. Nothing is lost and nothing is half-applied, whichever comes first.
- **Every change is an event.** Consolidation records each status change, merge, correction and note in the `events`
  table with who and when (the audit trail).

**The edge cases, and how this design answers them.**

| Case | What happens |
|---|---|
| Reviewer decides while a flight is being published | The decision waits in the new `pending.csv` and is applied on the next run (the reviewer's Apply, or the next flight). |
| Reviewer verifies an obstacle the same flight just cleared | Both are events. The human decision is applied first in each run (human authority before machine evidence); a later flight can still clear it, and that shows in the trail. |
| Two reviewers decide the same obstacle differently | Both rows are kept; the later `decided_at` wins. A fielded build should flag it for a supervisor instead. |
| Someone edits the package layer directly in QGIS | Still read as decisions, but the next run rewrites the layer. That's why the panel exists. |

**Fielded design.**
- **Comments and notes as their own table**, keyed by `obstacle_id`, append-only, with author and time. They are
  never stored in the layers ADIS rewrites, so a publish can never overwrite them. The GIS shows them through a
  relate/join, and the review panel shows the thread.
- **Many EOC laptops, one record: built for laptop + SAS Viya (§5).** Each site keeps the same ledger and syncs
  entries, not tables. In the field, a database or hosted service can carry the ledger in place of files. Comments
  become one more entry kind.
- **Conflict rules stated up front.** A human decision beats machine evidence. The newest human decision wins, and
  conflicting ones go to a supervisor. Safety-critical types (structures, power lines, damage) never auto-clear.
- **Over a PACE plan**, events are as small as the obstacle CSV: a few hundred bytes. Comments ride the same channels.

**ArcGIS equivalent.**
- The package becomes a hosted feature layer (or a file geodatabase offline), with editor tracking switched on.
- Comments become a related table.
- The review list becomes an ArcGIS Pro task or a table view with edit actions.
- Field Maps / offline areas sync edits the same way: edits are queued and replayed on reconnect.
- ADIS keeps writing only its own layers.

## 2. One drop for the drone team

**Now (built).** The drone team has a folder:
- `inbox\fast` takes single photos as they come off the aircraft. Each is placed from its own EXIF (GPS, height,
  heading, focal length), scored and published in under a minute per photo.
- `inbox\survey` takes a survey folder. ODM builds the orthophoto first, then it goes down the same path.

The EOC side needs no clicks: QGIS reloads, and the review panel shows what the inbox is doing.

**Way ahead.**
- One drop for both lanes: ADIS reads the SD card, scores every frame in the fast lane at once, and queues the
  overlapping set for photogrammetry. The survey result then replaces the fast-lane estimates.
- An upload page for phones and tablets for teams without a laptop.
- Direct pull from the drone's controller or a cloud drone service when there is a link.

## 3. Fast-lane placement accuracy

**Now.** A single photo is placed as if it looked straight down from its GPS position: footprint from height and
35 mm focal length, turned north-up by the gimbal heading. Its error is the GPS error plus any camera tilt.

**Way ahead.**
- Use the full camera model and the drone's tilt and RTK position where available.
- Measure the fast-lane offset against the team's own drone survey orthophoto. That's the "location accuracy" number
  in the video plan.

## 4. More sources into the same queue

Voice (radio transcripts), text (911 / 311 / social) and data feeds (DOT closures, utility outages) enter as reports
on their own channel. They go through the same consolidation, the same review queue and the same clearing order,
like the `simulated` channel the demo already uses.

## 5. SAS when connected, laptop when not

- **SAS Viya** (connected): governed models (Model Manager), streaming scoring (ESP), the network solve (optNetwork)
  and reporting (VA).
- **The laptop** (disconnected): same model file, same consolidation rules, same solve (networkx; it matched SAS's
  order exactly on the same nine obstacles).

**One record online and offline (built).** The single source of truth is the **ledger** (`pipeline/ledger.py`), not a
table and not the CSV:
- **What it holds.** Every input is recorded once and never changed: each scored flight (a report batch), each set
  of reviewer decisions, and each consolidation run (when it ran and on what).
- **The state is a replay.** The obstacle state and everything published from it (the map package, the CAS
  `KL_*` tables) are consolidation replayed over the ledger.
- **Every node gets the same answer.** Consolidation is deterministic: an obstacle's id comes from the report that
  founded it.
- **Offline,** the laptop keeps recording: inbox flights, panel decisions, Apply.
- **When a link comes up,** `sas/sync_ledger.py` pulls `adis_ledger.zip` from My Folder, checks it, merges it
  (a set union, so the order of syncs never matters), replays, and pushes the merged ledger back. The next
  "ADIS process batch" run in SAS merges the same ledger and replays it, so the CAS tables carry the laptop's
  flights and decisions. A flight the ledger already holds isn't scored again.
- **Late arrivals.** A decision made offline at 22:15 that reaches the other node after its 22:30 flight is
  replayed in time order: that node rebuilds its state from the ledger.
- **Two nodes scored the same flight.** The first copy recorded is the record on every node. A decision made
  against the other copy still lands: decisions carry the obstacle's report ids and location, and are matched by
  id, then reports, then place (15 m).
- **Tamper evidence.** Every file is stored under its SHA-256, and every entry is hashed and chained per node.
  `verify` names an edited file, an edited entry or a missing one, and a merge refuses a ledger that fails it.
- **A rebuilt node is refused.** If a node's history differs from the copy already shared (the demo's reset rebuilds
  the laptop's day), the merge stops and says so instead of mixing two histories. For demo retakes,
  `sync_ledger.py --restart` replaces this laptop's history in the shared copy and keeps what SAS recorded.
- **Tested in SAS Viya (2026-10-27):** SAS scored Flights A/B and started the shared ledger; the laptop synced
  (pulled 5 entries, pushed 74); the next SAS run replayed 17 runs to the same 61 obstacles, ids, statuses and
  confidences as the laptop, and published them to the CAS tables.
- **Tested on the laptop:** two nodes diverged (an inbox flight on one, a reviewer decision timed earlier on the
  other) and converged to identical obstacles, ids, statuses and confidences. A simulated SAS node scored Flights
  A/B with its own ids; after the merge nothing was double-counted and the laptop's verify still applied.
