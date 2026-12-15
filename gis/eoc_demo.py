"""Offline EOC demo (step 5): the field laptop's obstacle package, the QGIS project that reads it, and the reviewer
loop, repeatable for recording.

  reset   rebuild the state the SAS batch produced (Flight A at 14:00, Flight B at 20:00 on Sat 10 Oct, simulated)
          from the local batches, plus the SIMULATED city-wide scenario that step 6 ranks (network/
          build_demo_obstacles.py): its reports enter through consolidation on channel "simulated", and the ones step 6
          treats as confirmed get a reviewer decision. Plus the early-aftermath flights (gis/aftermath_flights.py: real
          photos, model detections, SIMULATED places) through the day: repeat sightings go on the EOC map, single
          sightings fill the review queue, and engineer teams clear three roads at 17:30. Consolidation runs on the
          hour after each flight. Sherman Avenue stays in review for clip H; step 6 ranked the 9 it had.
  apply   apply the reviewer's decisions and rewrite the package; QGIS reloads the layers by itself
  update  one ADIS run on new evidence: --batch <obstacles.gpkg> (repeatable) [--as-of ISO]; pipeline/adis_inbox.py
          calls it after each flight it scores

The ledger (data/eoc_demo/ledger, pipeline/ledger.py) is the single source of truth: every batch, every set of
decisions and every run is recorded there once, and state.gpkg is consolidation replayed over it. Reset builds the
day's ledger and replays it; Apply and the inbox add to it. merge <ledger folder or .zip> takes in another node's
ledger (sas/sync_ledger.py brings SAS Viya's) and replays: both sides end with the same obstacles and ids.

One writer: every run takes ADIS_LOCK, so the inbox and a reviewer's Apply never write the state at once. Reviewers
never write the state or the package: the ADIS review panel in QGIS appends their decisions to decisions/pending.csv,
and the next run takes that file whole (moved to decisions/applied/) and applies it. Edits to the package's
review_queue layer (QGIS editing) still count too. The scenario clock (clock.txt) only moves forward: a run is
processed at the later of the last run and the new evidence.

Run from the "SAS Hackathon" folder:  cv/.venv/Scripts/python.exe gis/eoc_demo.py reset|apply
(or double-click the .bat files in data/eoc_demo/). Build the QGIS project once with gis/make_qgis_project.py.
"""

import csv
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager

import geopandas as gpd
import pandas as pd
from shapely.geometry import Point

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "pipeline"))
from ledger import Ledger  # noqa: E402

ROOT = "data/eoc_demo"
STATE = f"{ROOT}/state.gpkg"
PACKAGE = f"{ROOT}/package/adis_package.gpkg"
BATCHES = "data/consolidation_test/batches"
FLIGHTS = [("2026-10-10T15:00:00+00:00", ["flightA_site1", "flightA_site2"]),  # consolidation runs at flight + 1 h
           ("2026-10-10T21:00:00+00:00", ["flightB_site1"])]
SIMULATED = "data/network/panama_city/obstacles_demo.csv"  # rows with cause SIMULATED: the step 6 scenario
SIM_BATCH, SIM_DECISIONS = f"{ROOT}/simulated_batch.gpkg", f"{ROOT}/simulated_decisions.csv"
SIM_AS_OF = "2026-10-10T21:30:00+00:00"
AFTERMATH = f"{ROOT}/aftermath/flights.json"
CLEARINGS = f"{ROOT}/aftermath/clearing_decisions.csv"
REVIEW_AS_OF = "2026-10-10T22:00:00+00:00"  # the scenario clock after reset: the reviewer works an hour after Flight B
CLOCK, ADIS_LOCK = f"{ROOT}/clock.txt", f"{ROOT}/adis.lock"
JOURNAL, APPLIED = f"{ROOT}/decisions/pending.csv", f"{ROOT}/decisions/applied"
JOURNAL_FIELDS = ["obstacle_id", "decision", "corrected_type", "reviewer", "decided_at", "note"]
DECISION_FIELDS = ["obstacle_id", "report_ids", "lon", "lat", "decision", "corrected_type", "reviewer", "decided_at",
                   "note"]
LEDGER = f"{ROOT}/ledger"
NODE = os.environ.get("ADIS_NODE", "field-laptop")  # this machine's name in the ledger
COPIES = {"data/network/panama_city/links.geojson": "basemap/panama_city_streets.geojson",
          "data/network/panama_city/facilities.csv": "basemap/facilities.csv",
          "data/consolidation_test/scenes/site1_15121/15121_synthetic_ortho.tif": "imagery/site1_west_14th_street.tif",
          "data/consolidation_test/scenes/site2_11358/11358_synthetic_ortho.tif": "imagery/site2_sherman_avenue.tif"}


QUIET = False  # the inbox sets it: stage output only when a stage fails


def py(*args):
    if not QUIET:
        subprocess.run([sys.executable, *args], check=True)
        return
    r = subprocess.run([sys.executable, *args], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"{args[0]} failed:\n{r.stdout[-1500:]}\n{r.stderr[-1500:]}")


def export():
    py("pipeline/export_package.py", "--state", STATE, "--imagery", f"{ROOT}/imagery")
    py("network/offline_priority.py", "--package", PACKAGE)  # step 6 offline + the SAS run's ranking


BATS = {"Reset demo.bat": r"gis\eoc_demo.py reset", "Apply review decisions.bat": r"gis\eoc_demo.py apply",
        "Start ADIS inbox.bat": r"pipeline\adis_inbox.py", "Sync with SAS.bat": r"sas\sync_ledger.py"}


@contextmanager
def adis_lock(wait_s=900, stale_s=1800):
    """Only one ADIS run writes the state at a time (inbox, apply, reset); a crashed run's lock goes stale."""
    t0 = time.time()
    while True:
        try:
            fd = os.open(ADIS_LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            try:
                if time.time() - os.path.getmtime(ADIS_LOCK) > stale_s:
                    os.remove(ADIS_LOCK)
                    continue
            except OSError:
                continue
            if time.time() - t0 > wait_s:
                raise SystemExit("another ADIS run still holds " + ADIS_LOCK)
            time.sleep(1)
    os.write(fd, str(os.getpid()).encode())
    os.close(fd)
    try:
        yield
    finally:
        os.remove(ADIS_LOCK)


def ledger():
    return Ledger(LEDGER, NODE)


def clock():
    """The scenario clock: the latest run in the ledger, or the reviewer's time after reset if that is later."""
    c = open(CLOCK).read().strip() if os.path.exists(CLOCK) else REVIEW_AS_OF
    return max(c, ledger().clock() or "")


def replay():
    n = ledger().replay(STATE, runner=lambda args: py(*args))
    open(CLOCK, "w").write(clock())
    return n


def write_decisions(rows, path):
    """Decisions as the ledger keeps them: each also names the obstacle's reports and its place, so it still finds
    the obstacle on a node where (before a merge) the obstacle had another id."""
    by_obs, where = {}, {}
    if os.path.exists(STATE):
        reps = gpd.read_file(STATE, layer="reports", ignore_geometry=True)
        by_obs = reps.groupby("obstacle_id")["report_id"].apply(lambda r: ";".join(sorted(r))).to_dict()
        ob = gpd.read_file(STATE, layer="obstacles").to_crs(4326)
        where = {i: (round(g.x, 7), round(g.y, 7)) for i, g in zip(ob["obstacle_id"], ob.geometry)}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, DECISION_FIELDS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            oid = r.get("obstacle_id", "")
            lon, lat = where.get(oid, ("", ""))
            w.writerow({**r, "report_ids": r.get("report_ids") or by_obs.get(oid, ""),
                        "lon": r.get("lon") or lon, "lat": r.get("lat") or lat})
    return path


def take_journal():
    """The reviewers' decisions since the last run (panel journal + edits to the package's review_queue layer), as
    one decisions file for the ledger; the panel starts a fresh journal."""
    rows = []
    if os.path.exists(JOURNAL):
        os.makedirs(APPLIED, exist_ok=True)
        dst = os.path.join(APPLIED, dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f") + ".csv")
        for _ in range(20):  # the panel holds the file open only while appending a row
            try:
                os.replace(JOURNAL, dst)
                rows += list(csv.DictReader(open(dst, encoding="utf-8-sig")))
                break
            except PermissionError:
                time.sleep(0.25)
    if os.path.exists(PACKAGE):
        q = gpd.read_file(PACKAGE, layer="review_queue", ignore_geometry=True).fillna("").astype(str)
        rows += q[q["decision"].str.strip() != ""].to_dict("records")
    if not rows:
        return None
    return write_decisions(rows, os.path.join(APPLIED, "ledger_" + dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                                              + ".csv"))


def simulated_batch():
    """Reports for the SIMULATED scenario rows, in the batch format consolidation reads (channel "simulated")."""
    d = pd.read_csv(SIMULATED)
    d = d[(d["cause"] == "SIMULATED") & d["status"].isin(["active", "verified", "pending_review"])]
    pts = gpd.GeoDataFrame(d, geometry=[Point(x, y) for x, y in zip(d["lon"], d["lat"])], crs=4326)
    fps = pts.to_crs(32616).buffer(6).to_crs(4326)  # nominal 6 m footprint: a simulated report has no outline
    rows = pd.DataFrame({"report_id": [f"sim-{i[:8]}" for i in d["obstacle_id"]], "obstacle_id": "",
                         "channel": "simulated", "source_id": "simulated_scenario", "received_at": d["last_confirmed_at"],
                         "observed_at": d["last_confirmed_at"], "type_guess": d["type"], "cause_guess": "SIMULATED",
                         "passability_guess": d["passability"], "location_uncertainty_m": 10.0,
                         "extraction_confidence": d["confidence"], "evidence_ref": d["description"],
                         "model_or_parser_version": "SIMULATED scenario (network/simulate_obstacles.py)",
                         "class_label": d["type"], "footprint_area_m2": 113.1, "street": d["label"]})
    if os.path.exists(SIM_BATCH):
        os.remove(SIM_BATCH)
    gpd.GeoDataFrame(rows, geometry=pts.geometry.values, crs=4326).to_file(SIM_BATCH, layer="report_points")
    gpd.GeoDataFrame(rows, geometry=fps.values, crs=4326).to_file(SIM_BATCH, layer="report_footprints")
    return dict(zip(rows["report_id"], d["status"]))


def verify_simulated(wanted):
    """Reviewer decisions for the scenario rows step 6 treats as confirmed (active / verified), by report."""
    return write_decisions([{"report_ids": rid, "decision": "verify", "reviewer": "eoc_ops",
                             "decided_at": "2026-10-10T21:15:00+00:00", "note": "SIMULATED scenario"}
                            for rid, st in sorted(wanted.items()) if st in ("active", "verified")], SIM_DECISIONS)


def schedule():
    """Consolidation runs, oldest first: {as_of: [batches]}; aftermath flights run on the next full hour."""
    runs = {}
    for as_of, flights in FLIGHTS:
        runs.setdefault(as_of, []).extend(f"{BATCHES}/{f}/obstacles.gpkg" for f in flights)
    af = json.load(open(AFTERMATH)) if os.path.exists(AFTERMATH) else {"flights": []}
    for f in af["flights"]:
        t = dt.datetime.fromisoformat(f["observed_at"])
        runs.setdefault((t.replace(minute=0) + dt.timedelta(hours=1)).isoformat(), []).append(f["batch"])
    return dict(sorted(runs.items())), af


def clear_roads(af):
    """Engineer teams report the CLEARED scenes' roads open: decision "clear" on what their photos reported (by
    report, so it needs no state)."""
    keys = {k for k, p in af.get("placements", {}).items() if p["plan"] == "cleared"}
    rows = []
    for i, k in enumerate(sorted(keys)):
        for f in af["flights"]:
            if f["key"] == k:
                for rid in sorted(gpd.read_file(f["batch"], layer="report_points", ignore_geometry=True)["report_id"]):
                    rows.append({"report_ids": rid, "decision": "clear", "reviewer": f"ENG TM {i % 3 + 1}",
                                 "decided_at": af["clear_at"], "note": "SIMULATED: crew reports road open"})
    return write_decisions(rows, CLEARINGS)


def reset():
    for name, cmd in BATS.items():  # double-click launchers for the recording
        open(os.path.join(ROOT, name), "w", newline="").write(
            f'@echo off\r\ncd /d "%~dp0..\\.."\r\necho ADIS: {name[:-4]}...\r\n'
            f'cv\\.venv\\Scripts\\python.exe {cmd}\r\ntimeout /t 4 >nul\r\n')
    for src, dst in COPIES.items():  # offline basemap + drone imagery next to the package
        dst = os.path.join(ROOT, dst)
        if not os.path.exists(dst):
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy(src, dst)
    with adis_lock():
        rebuild()


def rebuild():
    for f in (STATE, STATE + ".runs.json", JOURNAL, CLOCK, f"{ROOT}/imagery/inbox.vrt"):
        if os.path.exists(f):
            os.remove(f)
    for d in (LEDGER, f"{ROOT}/ledger_incoming", APPLIED, f"{ROOT}/imagery/inbox", f"{ROOT}/inbox_work", f"{ROOT}/inbox/processed",
              f"{ROOT}/inbox/failed"):
        shutil.rmtree(d, ignore_errors=True)  # what the inbox scored since: each take starts from the same day
    led = ledger()  # the day so far, recorded as it happened; the state is then its replay
    wanted = simulated_batch()
    runs, af = schedule()
    cleared = False
    for as_of, batches in runs.items():
        if af["flights"] and not cleared and as_of > af["clear_at"]:
            led.add_run(af["clear_at"], [led.add_decisions(clear_roads(af))])
            cleared = True
        keys = [led.add_batch(b) for b in batches]
        if as_of == FLIGHTS[-1][0]:  # scenario reports arrive by Flight B's run
            keys.append(led.add_batch(SIM_BATCH, "batch:simulated_scenario"))
        led.add_run(as_of, keys)
    led.add_run(SIM_AS_OF, [led.add_decisions(verify_simulated(wanted))])
    replay()
    export()
    open(CLOCK, "w").write(REVIEW_AS_OF)


def update(batches=(), as_of=None):
    """One run: new batches + every decision made since the last run, recorded in the ledger and replayed onto the
    state -> package (QGIS reloads)."""
    with adis_lock():
        led = ledger()
        now = max(clock(), as_of or "")  # one format throughout (ISO, +00:00), so strings compare as times
        keys = [led.add_batch(b) for b in batches]
        d = take_journal()
        if d:
            keys.append(led.add_decisions(d))
        led.add_run(now, keys)
        replay()
        export()


def apply():
    update()


def merge(other, drop_own=False):
    """Take in another node's ledger (folder or .zip bundle) and replay; returns the entries added.
    drop_own: ignore what the other ledger holds of this laptop's own history (demo restart after a reset)."""
    with adis_lock():
        if other.lower().endswith(".zip"):
            other = Ledger.unbundle(other, f"{ROOT}/ledger_incoming")
        if drop_own:
            index = os.path.join(other, "entries.jsonl")
            lines = open(index, encoding="utf-8").read().splitlines()
            open(index, "w", encoding="utf-8", newline="\n").write(
                "".join(ln + "\n" for ln in lines if json.loads(ln)["node"] != NODE))
        bad = Ledger(other, NODE).verify()
        if bad:
            raise SystemExit("incoming ledger failed its integrity check: " + "; ".join(bad[:5]))
        try:
            n = ledger().merge(other)
        except ValueError as e:
            raise SystemExit(f"not merged: {e}. After a demo reset, start the shared record over with "
                             "sas/sync_ledger.py --restart")
        if n:
            replay()
            export()
        return n


if __name__ == "__main__":
    if sys.argv[1] == "update":
        import argparse
        ap = argparse.ArgumentParser()
        ap.add_argument("cmd")
        ap.add_argument("--batch", action="append", default=[])
        ap.add_argument("--as-of")
        a = ap.parse_args()
        update(a.batch, a.as_of)
    elif sys.argv[1] == "merge":
        print(f"ledger: {merge(sys.argv[2])} new entries merged")
    elif sys.argv[1] == "verify":
        bad = ledger().verify()
        print("ledger intact" if not bad else "\n".join(bad))
    else:
        {"reset": reset, "apply": apply}[sys.argv[1]]()
