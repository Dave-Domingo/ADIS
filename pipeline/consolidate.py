"""Consolidation: report records -> maintained obstacle records (docs/stage_contracts.md §2.1, §3).

Each run (V2 snapshot semantics, P3) reads the previous state, applies new evidence, and writes the new state:

  inputs   --state <state.gpkg>       previous state (created if missing)
           --batch <obstacles.gpkg>    one or more V-4 outputs (report_points, report_footprints, coverage)
           --decisions <csv|gpkg>      optional reviewer decisions (repeatable): obstacle_id, decision
                                       (verify|reject|clear|reopen|correct), reviewer, decided_at, note; correct also
                                       takes corrected_type (the reviewer fixes the type and confirms it);
                                       report_ids (;-separated) find the obstacle when obstacle_id is blank or unknown
  steps    1. reviewer decisions        (human authority first)
           2. match each new report to an open obstacle (§3.3): compatible type, footprints within the combined
              location uncertainty, observed within the obstacle's TTL window; else create a new obstacle
           3. confidence (§3.2, hackathon build): noisy-OR of supporting report confidences, each decayed by age
              (half-life per type); repeat sightings across flights raise it
           4. status bands: >= auto_publish -> active (unless safety-critical -> pending_review);
              >= review -> pending_review; else reported (held, not on the map)
           5. negative evidence (§3.1): an open obstacle whose footprint lies inside a later flight's coverage with
              no matching report -> cleared (never for safety-critical: flagged for review instead)
           6. expiry: no reconfirmation within the type TTL -> expired (never for safety-critical)
  outputs  state.gpkg layers: obstacles (points), obstacle_footprints, reports, coverage, events (audit trail)
           exports/: eoc_active.* (what the EOC map shows), review_queue.* (sorted for reviewers), shapefile/, CSV

Usage: python consolidate.py --state STATE.gpkg --batch B1.gpkg [--batch B2.gpkg ...] [--decisions D.csv]
                             [--as-of ISO8601] [--observed-at ISO8601 (override for batches without capture time)]
"""

import argparse
import csv
import datetime as dt
import json
import math
import os
import uuid

import geopandas as gpd
import pandas as pd
from shapely.ops import unary_union

# §2.3 vocabulary rules: TTL (hours, None = never expires), confidence half-life (hours), safety-critical flag.
TYPE_RULES = {
    "road_blocked":      {"ttl_h": 72,   "half_life_h": 48,  "safety": False, "cost_factor": None},
    "road_flooded":      {"ttl_h": 48,   "half_life_h": 24,  "safety": False, "cost_factor": None},
    "road_damaged":      {"ttl_h": None, "half_life_h": 168, "safety": True,  "cost_factor": None},
    "vehicle_on_road":   {"ttl_h": 12,   "half_life_h": 6,   "safety": False, "cost_factor": 3.0},
    "structure_on_road": {"ttl_h": None, "half_life_h": 168, "safety": True,  "cost_factor": None},
    "hazard_power_line": {"ttl_h": None, "half_life_h": 168, "safety": True,  "cost_factor": None},
    "other":             {"ttl_h": 24,   "half_life_h": 12,  "safety": False, "cost_factor": None},
}
COMPATIBLE = {("road_blocked", "road_flooded"), ("road_flooded", "road_blocked")}
OPEN = ("reported", "pending_review", "verified", "active")
BANDS = {"auto_publish": 0.95, "review": 0.50}  # P15: one vision detection (~0.6-0.9) -> review; repeat -> active
WORK_CRS = None  # set per run to a local UTM for metric geometry
DECISION_MATCH_M = 15.0  # a decision found by location: its obstacle's footprint within this distance
ID_NS = uuid.UUID("6f1c2a52-9d3e-4c1b-8a57-adb5e0a1d001")  # ADIS: deterministic obstacle and event ids

OBSTACLE_FIELDS = ["obstacle_id", "type", "cause", "passability", "location_uncertainty_m", "status", "status_reason",
                   "confidence", "first_observed_at", "last_confirmed_at", "updated_at", "expires_at",
                   "corroboration_count", "report_count", "pass_count", "source_channels", "safety_critical",
                   "neg_evidence_count", "network_cost_factor", "description", "footprint_area_m2", "decided_by",
                   "priority_score", "impact_summary", "road_segment_id", "snap_distance_m"]
SHP_ALIASES = {"obstacle_id": "obst_id", "location_uncertainty_m": "loc_unc_m", "status_reason": "stat_rsn",
               "confidence": "conf", "first_observed_at": "first_obs", "last_confirmed_at": "last_conf",
               "updated_at": "updated", "expires_at": "expires", "corroboration_count": "corrob_n",
               "report_count": "report_n", "pass_count": "pass_n", "source_channels": "channels",
               "safety_critical": "safety", "neg_evidence_count": "neg_ev_n", "network_cost_factor": "cost_fac",
               "description": "descr", "footprint_area_m2": "area_m2", "decided_by": "decided_by",
               "priority_score": "priority", "impact_summary": "impact", "road_segment_id": "road_seg",
               "snap_distance_m": "snap_d_m", "passability": "passable"}


def ts(s):
    """ISO 8601 -> aware datetime (naive values are taken as UTC)."""
    if not s or (isinstance(s, float) and math.isnan(s)):
        return None
    d = dt.datetime.fromisoformat(str(s))
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


def iso(d):
    return d.isoformat(timespec="seconds") if d else ""


def load_layer(path, layer):
    try:
        return gpd.read_file(path, layer=layer)
    except Exception:
        return None


class State:
    def __init__(self, path):
        self.path = path
        self.obstacles = load_layer(path, "obstacle_footprints") if os.path.exists(path) else None
        self.reports = load_layer(path, "reports") if os.path.exists(path) else None
        self.coverage = load_layer(path, "coverage") if os.path.exists(path) else None
        ev = load_layer(path, "events") if os.path.exists(path) else None
        self.events = [] if ev is None else ev.drop(columns="geometry", errors="ignore").to_dict("records")
        self.new_events = []
        # obstacles as dicts keyed by id, geometry in WORK_CRS
        self.obs = {}
        if self.obstacles is not None and len(self.obstacles):
            for rec, geom in zip(self.obstacles.drop(columns="geometry").to_dict("records"),
                                 self.obstacles.geometry.to_crs(WORK_CRS)):
                rec["_geom"] = geom; self.obs[rec["obstacle_id"]] = rec
        self.report_rows = [] if self.reports is None else list(zip(
            self.reports.drop(columns="geometry").to_dict("records"), self.reports.geometry.to_crs(WORK_CRS)))

    def event(self, now, kind, oid, frm="", to="", detail="", report_id=""):
        n = len(self.events) + len(self.new_events)  # ids from content, so every node replaying a ledger agrees
        eid = str(uuid.uuid5(ID_NS, f"event|{n}|{iso(now)}|{kind}|{oid}|{report_id}"))
        self.new_events.append({"event_id": eid, "at": iso(now), "event": kind, "obstacle_id": oid,
                                "report_id": report_id, "from_status": frm, "to_status": to, "detail": detail})

    def set_status(self, now, o, to, reason):
        if o["status"] != to:
            self.event(now, "status_change", o["obstacle_id"], o["status"], to, reason)
            o["status"], o["status_reason"], o["updated_at"] = to, reason, iso(now)


def confidence(reports_for_obstacle, now, half_life_h):
    """Noisy-OR of supporting report confidences, each decayed by age (hackathon build of §3.2)."""
    p_none = 1.0
    for r in reports_for_obstacle:
        age_h = max(0.0, (now - ts(r["observed_at"] or r["received_at"])).total_seconds() / 3600)
        p_none *= 1 - float(r["extraction_confidence"]) * 0.5 ** (age_h / half_life_h)
    return round(1 - p_none, 4)


def refresh(o, reps, now):
    rule = TYPE_RULES.get(o["type"], TYPE_RULES["other"])
    o["confidence"] = confidence(reps, now, rule["half_life_h"])
    o["report_count"] = len(reps)
    o["pass_count"] = len({r["source_id"] for r in reps})
    chans = sorted({r["channel"] for r in reps})
    o["source_channels"], o["corroboration_count"] = ";".join(chans), len(chans)
    seen = [ts(r["observed_at"] or r["received_at"]) for r in reps]
    o["first_observed_at"], o["last_confirmed_at"] = iso(min(seen)), iso(max(seen))
    o["expires_at"] = iso(max(seen) + dt.timedelta(hours=rule["ttl_h"])) if rule["ttl_h"] else ""
    o["safety_critical"] = bool(rule["safety"])
    o["network_cost_factor"] = rule["cost_factor"]
    o["description"] = (f"{o['type'].replace('_', ' ')} ({o['cause']}), seen {o['report_count']}x on "
                        f"{o['pass_count']} pass(es) via {o['source_channels']}, confidence {o['confidence']:.2f}")


def nearest(st, lon, lat, max_m=DECISION_MATCH_M):
    """The obstacle nearest a decision's location (within max_m of its footprint), for decisions whose obstacle
    and reports only exist under other ids on this node."""
    p = gpd.GeoSeries.from_xy([lon], [lat], crs=4326).to_crs(WORK_CRS).iloc[0]
    best = min(((o["_geom"].distance(p), o) for o in st.obs.values()), key=lambda x: x[0], default=(None, None))
    return best[1] if best[0] is not None and best[0] <= max_m else None


def main():
    global WORK_CRS
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--state", required=True)
    ap.add_argument("--batch", action="append", default=[])
    ap.add_argument("--decisions", action="append", default=[])
    ap.add_argument("--as-of", help="Processing time (ISO 8601); default now")
    ap.add_argument("--observed-at", help="Override observed_at for batch reports/coverage lacking it")
    ap.add_argument("--clear-after", type=int, default=1, help="Negative-evidence passes needed to auto-clear")
    ap.add_argument("--coverage-share", type=float, default=0.8, help="Footprint share inside coverage to count")
    a = ap.parse_args()
    now = ts(a.as_of) if a.as_of else dt.datetime.now(dt.timezone.utc)

    # local metric CRS from the first batch (or existing state)
    probe = load_layer(a.batch[0], "coverage") if a.batch else load_layer(a.state, "obstacle_footprints")
    WORK_CRS = probe.estimate_utm_crs() if probe is not None and len(probe) else "EPSG:3857"
    st = State(a.state)
    summary = {"as_of": iso(now), "decisions": 0, "new_reports": 0, "merged": 0, "created": 0, "cleared": 0,
               "expired": 0, "flagged_for_review": 0}

    # 1. reviewer decisions
    rows = []
    for path in a.decisions:
        if path.lower().endswith(".gpkg"):  # review_queue layer of the package, edited in a GIS
            rows += load_layer(path, "review_queue").drop(columns="geometry").fillna("").astype(str).to_dict("records")
        else:
            rows += list(csv.DictReader(open(path, encoding="utf-8-sig")))
    if rows:
        by_report = {r["report_id"]: r["obstacle_id"] for r, _ in st.report_rows}
        seen = set()
        for d in rows:
            o = st.obs.get(d.get("obstacle_id", ""))
            if not o:  # decided on another node, or before a merge renamed it: find it by its reports
                oids = [by_report[r] for r in str(d.get("report_ids", "")).split(";") if r in by_report]
                o = st.obs.get(oids[0]) if oids else None
            if not o and str(d.get("lon", "")).strip() and str(d.get("lat", "")).strip():
                o = nearest(st, float(d["lon"]), float(d["lat"]))  # same imagery scored on two nodes: by place
            if not o or not d.get("decision", "").strip():  # blank = not decided yet
                continue
            if (o["obstacle_id"], d["decision"], d.get("decided_at")) in seen:
                continue
            seen.add((o["obstacle_id"], d["decision"], d.get("decided_at")))
            if d["decision"] == "correct":
                new = d.get("corrected_type", "").strip()
                if new not in TYPE_RULES:
                    continue
                if new != o["type"]:
                    st.event(ts(d.get("decided_at")) or now, "type_corrected", o["obstacle_id"], detail=f"{o['type']} -> {new}")
                    r = TYPE_RULES[new]
                    o["type"], o["safety_critical"], o["network_cost_factor"] = new, r["safety"], r["cost_factor"]
                    if r["cost_factor"]:
                        o["passability"] = "partial"  # passable at a cost (e.g. a vehicle on one lane)
            to = {"verify": "active", "correct": "active", "reject": "rejected", "clear": "cleared",
                  "reopen": "pending_review"}[d["decision"]]
            st.set_status(ts(d.get("decided_at")) or now, o, to, f"reviewer:{d['decision']} ({d.get('note', '')})".strip())
            o["decided_by"] = d.get("reviewer", "")
            summary["decisions"] += 1

    # 2-4. new reports
    batch_cov = []
    for path in a.batch:
        pts = load_layer(path, "report_points"); fps = load_layer(path, "report_footprints"); cov = load_layer(path, "coverage")
        if cov is not None and len(cov):
            cov = cov.copy()
            if a.observed_at:
                cov["observed_at"] = cov["observed_at"].replace("", a.observed_at).fillna(a.observed_at)
            batch_cov.append(cov)
        if pts is None or not len(pts):
            continue
        fp_by_id = dict(zip(fps["report_id"], fps.geometry.to_crs(WORK_CRS)))
        for rec in pts.drop(columns="geometry").to_dict("records"):
            if a.observed_at and not rec.get("observed_at"):
                rec["observed_at"] = a.observed_at
            geom = fp_by_id.get(rec["report_id"])
            rtime = ts(rec["observed_at"] or rec["received_at"])
            summary["new_reports"] += 1
            # candidate obstacles: open, compatible type, within TTL window, footprints within combined uncertainty
            best, best_d = None, None
            for o in st.obs.values():
                if o["status"] not in OPEN:
                    continue
                if o["type"] != rec["type_guess"] and (o["type"], rec["type_guess"]) not in COMPATIBLE:
                    continue
                ttl = TYPE_RULES.get(o["type"], TYPE_RULES["other"])["ttl_h"]
                if ttl and abs((rtime - ts(o["last_confirmed_at"])).total_seconds()) > ttl * 3600:
                    continue
                d = geom.distance(o["_geom"])
                if d <= float(rec["location_uncertainty_m"]) + float(o["location_uncertainty_m"]) and (best_d is None or d < best_d):
                    best, best_d = o, d
            if best is None:
                oid = str(uuid.uuid5(ID_NS, "obstacle|" + rec["report_id"]))  # named after its founding report
                best = {k: None for k in OBSTACLE_FIELDS}
                best.update(obstacle_id=oid, type=rec["type_guess"], cause=rec["cause_guess"],
                            passability=rec["passability_guess"], location_uncertainty_m=rec["location_uncertainty_m"],
                            status="reported", status_reason="new report", neg_evidence_count=0, decided_by="",
                            footprint_area_m2=rec.get("footprint_area_m2"), _geom=geom, updated_at=iso(now),
                            first_observed_at=iso(rtime), last_confirmed_at=iso(rtime))
                st.obs[oid] = best
                st.event(now, "created", oid, "", "reported", f"from {rec['source_id']}", rec["report_id"])
                summary["created"] += 1
            else:  # footprint is recomputed below from the obstacle's latest pass (union of its fragments)
                best["neg_evidence_count"] = 0
                best["updated_at"] = iso(now)
                best["last_confirmed_at"] = iso(max(rtime, ts(best["last_confirmed_at"]) or rtime))
                st.event(now, "merged", best["obstacle_id"], best["status"], best["status"],
                         f"distance {best_d:.1f} m, from {rec['source_id']}", rec["report_id"])
                summary["merged"] += 1
            rec["obstacle_id"] = best["obstacle_id"]
            st.report_rows.append((rec, geom))

    # refresh derived fields + status bands for every open obstacle
    reps_by_obs = {}
    for rec, g in st.report_rows:
        reps_by_obs.setdefault(rec["obstacle_id"], []).append((rec, g))
    for o in st.obs.values():
        if o["status"] not in OPEN:
            continue
        pairs = reps_by_obs.get(o["obstacle_id"], [])
        if pairs:  # current extent = union of the footprints seen on the obstacle's most recent pass
            latest = max(ts(r["observed_at"] or r["received_at"]) for r, _ in pairs)
            o["_geom"] = unary_union([g for r, g in pairs if ts(r["observed_at"] or r["received_at"]) == latest])
            o["footprint_area_m2"] = round(o["_geom"].area, 2)
        refresh(o, [r for r, _ in pairs], now)
        if o["status"] in ("reported", "pending_review") and not (o.get("decided_by") or "").strip():
            if o["confidence"] >= BANDS["auto_publish"] and not o["safety_critical"]:
                st.set_status(now, o, "active", f"auto-publish: confidence {o['confidence']:.2f} >= {BANDS['auto_publish']}")
            elif o["confidence"] >= BANDS["review"] or (o["safety_critical"] and o["confidence"] >= BANDS["review"] / 2):
                st.set_status(now, o, "pending_review", f"review band: confidence {o['confidence']:.2f}")
            else:
                st.set_status(now, o, "reported", f"held: confidence {o['confidence']:.2f} < {BANDS['review']}")

    # 5. negative evidence: imaged again, nothing found
    for cov in batch_cov:
        for c in cov.to_crs(WORK_CRS).itertuples():
            ctime = ts(c.observed_at) or ts(c.received_at)
            if ctime is None:
                continue
            for o in st.obs.values():
                if o["status"] not in OPEN or ts(o["last_confirmed_at"]) >= ctime:
                    continue
                g = o["_geom"]
                if g.area and g.intersection(c.geometry).area / g.area >= a.coverage_share:
                    o["neg_evidence_count"] = int(o.get("neg_evidence_count") or 0) + 1
                    st.event(now, "negative_evidence", o["obstacle_id"], o["status"], o["status"],
                             f"imaged by {c.source_id} at {c.observed_at}, no detection")
                    if o["neg_evidence_count"] >= a.clear_after:
                        if o["safety_critical"]:
                            st.set_status(now, o, "pending_review", "negative evidence on safety-critical: human must clear")
                            summary["flagged_for_review"] += 1
                        else:
                            st.set_status(now, o, "cleared", f"negative evidence: {c.source_id}")
                            summary["cleared"] += 1

    # 6. expiry
    for o in st.obs.values():
        if o["status"] in OPEN and o.get("expires_at") and ts(o["expires_at"]) < now:
            if o["safety_critical"]:
                st.set_status(now, o, "pending_review", "TTL passed on safety-critical: human must decide")
            else:
                st.set_status(now, o, "expired", f"no reconfirmation since {o['last_confirmed_at']}")
                summary["expired"] += 1

    write(a, st, batch_cov, now, summary)


def write(a, st, batch_cov, now, summary):
    obs = list(st.obs.values())
    cols = OBSTACLE_FIELDS
    if obs:
        fp = gpd.GeoDataFrame([{k: o.get(k) for k in cols} for o in obs], geometry=[o["_geom"] for o in obs],
                              crs=WORK_CRS).to_crs(4326)
    else:
        fp = gpd.GeoDataFrame({c: [] for c in cols}, geometry=[], crs=4326)
    pts = fp.copy(); pts["geometry"] = fp.to_crs(WORK_CRS).geometry.representative_point().to_crs(4326) if len(fp) else fp.geometry
    if len(pts):
        pts["lon"], pts["lat"] = pts.geometry.x.round(7), pts.geometry.y.round(7)
    reps = gpd.GeoDataFrame([r for r, _ in st.report_rows], geometry=[g for _, g in st.report_rows], crs=WORK_CRS).to_crs(4326) \
        if st.report_rows else None
    covs = [c for c in ([st.coverage] if st.coverage is not None else []) + batch_cov if c is not None and len(c)]
    tmp = a.state + ".tmp"
    if os.path.exists(tmp):
        os.remove(tmp)
    pts.to_file(tmp, layer="obstacles", driver="GPKG", geometry_type="Point")
    fp.to_file(tmp, layer="obstacle_footprints", driver="GPKG", geometry_type="Polygon")
    if reps is not None:
        reps.to_file(tmp, layer="reports", driver="GPKG", geometry_type="Polygon")
    if covs:
        gpd.GeoDataFrame(pd.concat([c.to_crs(4326) for c in covs], ignore_index=True), crs=4326) \
            .to_file(tmp, layer="coverage", driver="GPKG", geometry_type="MultiPolygon", promote_to_multi=True)
    ev = st.events + st.new_events
    if ev:  # attribute-only table (audit trail)
        import pyogrio
        pyogrio.write_dataframe(pd.DataFrame(ev).astype(str), tmp, layer="events", driver="GPKG")
    os.replace(tmp, a.state)  # atomic: a crash never leaves a half-written state

    # exports: EOC map layer (active only) and reviewer queue
    out = os.path.join(os.path.dirname(os.path.abspath(a.state)), "exports"); os.makedirs(out, exist_ok=True)
    shp = os.path.join(out, "shapefile"); os.makedirs(shp, exist_ok=True)
    active = pts[pts["status"] == "active"] if len(pts) else pts
    queue = pts[pts["status"] == "pending_review"] if len(pts) else pts
    if len(queue):
        queue = queue.assign(_p=queue["priority_score"].fillna(-1)).sort_values(["_p", "confidence"], ascending=False).drop(columns="_p")
    for name, g in (("eoc_active", active), ("review_queue", queue)):
        g = gpd.GeoDataFrame(g, geometry="geometry", crs=4326)
        g.to_file(os.path.join(out, f"{name}.geojson"), driver="GeoJSON", geometry_type="Point")
        g.rename(columns=SHP_ALIASES).to_file(os.path.join(shp, f"{name}.shp"), driver="ESRI Shapefile", geometry_type="Point")
        g.drop(columns="geometry").to_csv(os.path.join(out, f"{name}.csv"), index=False)
    counts = pts["status"].value_counts().to_dict() if len(pts) else {}
    summary.update(status_counts=counts, events_this_run=len(st.new_events))
    json.dump(summary, open(os.path.join(out, "run_summary.json"), "w"), indent=2)
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
