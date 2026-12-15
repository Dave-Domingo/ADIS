"""ADIS ledger: the single source of truth for one ADIS deployment, online or offline.

Everything ADIS knows comes from two kinds of input: evidence (report batches: a scored flight, a set of simulated
or phoned-in reports) and human decisions (verify / reject / correct / clear / reopen). The ledger keeps every input
once, unchanged, plus a run record saying when consolidation took which inputs. The obstacle state (state.gpkg) and
everything published from it are a replay of the ledger: consolidation is deterministic (obstacle ids come from the
report that founded them), so any node holding the same ledger gets the same state.

  <ledger>/entries.jsonl       append-only; one JSON entry per line
  <ledger>/files/<sha256>.ext  each input file, stored under its own hash (never edited)

  entry   id (sha256 of the entry itself), node, seq + prev (this node's previous entry: a chain per node, so a
          removed or edited entry shows), kind (batch | decisions | run), key, recorded_at, and
          batch / decisions: sha256 + file;  run: as_of + inputs (keys)

Nodes (the field laptop, SAS Viya, a second laptop) each append their own entries. Sync = merge: copy over the
entries and files the other side lacks (a set union, so the order of syncs never matters), then replay. Two nodes may
have scored the same flight: a batch key is the imagery and its capture time, and of two batches with one key the
earliest recorded wins on every node. A run applies only keys no earlier run applied.

verify() checks every file against its hash, every entry against its id and every node's chain.
"""

import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile

FIELDS_RUN = ("as_of", "inputs")


def sha_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def entry_id(e):
    body = {k: v for k, v in e.items() if k != "id"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def norm_time(t):
    """ISO 8601 in one form (seconds, explicit offset), so keys and clocks compare as text."""
    d = dt.datetime.fromisoformat(str(t))
    d = d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    return d.astimezone(dt.timezone.utc).isoformat(timespec="seconds")


def batch_key(path):
    """The imagery a batch came from and when it was captured (coverage layer, else its reports), else its hash."""
    import geopandas as gpd
    for layer in ("coverage", "report_points"):
        try:
            g = gpd.read_file(path, layer=layer, ignore_geometry=True)
        except Exception:
            continue
        if len(g) and "source_id" in g and "observed_at" in g:
            src = sorted(set(g["source_id"].astype(str)))
            return f"batch:{'+'.join(src)}@{norm_time(min(g['observed_at'].astype(str)))}"
    return f"batch:sha256:{sha_file(path)}"


class Ledger:
    def __init__(self, path, node):
        self.path, self.node = path, node
        os.makedirs(os.path.join(path, "files"), exist_ok=True)
        self.index = os.path.join(path, "entries.jsonl")

    # ---- reading ----

    def entries(self):
        if not os.path.exists(self.index):
            return []
        with open(self.index, encoding="utf-8") as f:
            return [json.loads(x) for x in f if x.strip()]

    def file(self, e):
        return os.path.join(self.path, "files", e["file"])

    # ---- writing (append only) ----

    def _append(self, e):
        mine = [x for x in self.entries() if x["node"] == self.node]
        e = {"node": self.node, "seq": len(mine) + 1, "prev": mine[-1]["id"] if mine else "",
             "recorded_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="microseconds"), **e}
        e["id"] = entry_id(e)
        with open(self.index, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(e, sort_keys=True) + "\n")
        return e

    def _store(self, src):
        sha = sha_file(src)
        name = sha + os.path.splitext(src)[1].lower()
        dst = os.path.join(self.path, "files", name)
        if not os.path.exists(dst):
            shutil.copyfile(src, dst)
        return sha, name

    def add_batch(self, path, key=None):
        """A report batch (V-4 obstacles.gpkg or the same layers); returns its key."""
        key = key or batch_key(path)
        sha, name = self._store(path)
        if not any(e["kind"] == "batch" and e["sha256"] == sha for e in self.entries()):
            self._append({"kind": "batch", "key": key, "sha256": sha, "file": name})
        return key

    def add_decisions(self, path):
        """A decisions CSV (obstacle_id, report_ids, decision, corrected_type, reviewer, decided_at, note)."""
        sha, name = self._store(path)
        key = f"decisions:{sha}"
        if not any(e["key"] == key for e in self.entries()):
            self._append({"kind": "decisions", "key": key, "sha256": sha, "file": name})
        return key

    def add_run(self, as_of, inputs):
        return self._append({"kind": "run", "key": "", "as_of": norm_time(as_of), "inputs": list(inputs)})

    # ---- integrity ----

    def verify(self):
        """Problems found (empty = intact): edited files or entries, missing files, broken per-node chains."""
        bad, last = [], {}
        for e in sorted(self.entries(), key=lambda e: (e["node"], e["seq"])):
            if entry_id(e) != e["id"]:
                bad.append(f"entry {e['node']}#{e['seq']} was edited")
            if e["seq"] != last.get(e["node"], (0, ""))[0] + 1 or e["prev"] != last.get(e["node"], (0, ""))[1]:
                bad.append(f"chain of {e['node']} broken before #{e['seq']}")
            last[e["node"]] = (e["seq"], e["id"])
            if e.get("file"):
                f = self.file(e)
                if not os.path.exists(f):
                    bad.append(f"file missing for {e['node']}#{e['seq']}")
                elif sha_file(f) != e["sha256"]:
                    bad.append(f"file of {e['node']}#{e['seq']} was changed")
        return bad

    # ---- sync ----

    def merge(self, other):
        """Union with another ledger folder; returns the number of entries added."""
        have = self.entries()
        mine = {e["id"] for e in have}
        new = [e for e in Ledger(other, self.node).entries() if e["id"] not in mine]
        slots = {(e["node"], e["seq"]) for e in have}
        forks = sorted({e["node"] for e in new if (e["node"], e["seq"]) in slots})
        if forks:  # a node's history that differs from the one already held (a rebuilt or tampered node)
            raise ValueError(f"the other ledger holds a different history for {', '.join(forks)}")
        for e in new:
            if e.get("file"):
                src = os.path.join(other, "files", e["file"])
                dst = self.file(e)
                if not os.path.exists(dst):
                    shutil.copyfile(src, dst)
        if new:
            with open(self.index, "a", encoding="utf-8", newline="\n") as f:
                for e in sorted(new, key=lambda e: (e["node"], e["seq"])):
                    f.write(json.dumps(e, sort_keys=True) + "\n")
        return len(new)

    def bundle(self, zip_path):
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(self.index, "entries.jsonl")
            for f in sorted(os.listdir(os.path.join(self.path, "files"))):
                z.write(os.path.join(self.path, "files", f), f"files/{f}")

    @staticmethod
    def unbundle(zip_path, folder):
        shutil.rmtree(folder, ignore_errors=True)
        with zipfile.ZipFile(zip_path) as z:
            for n in z.namelist():  # only the two kinds of member a bundle has
                if n != "entries.jsonl" and not (n.startswith("files/") and "/" not in n[6:] and ".." not in n):
                    raise ValueError(f"unexpected member in ledger bundle: {n}")
            z.extractall(folder)
        return folder

    # ---- replay ----

    def plan(self):
        """Runs in order, each with the inputs it is the first to apply: [(run id, as_of, batches, decisions)]."""
        es = self.entries()
        winner = {}
        for e in sorted((e for e in es if e["kind"] in ("batch", "decisions")),
                        key=lambda e: (e["recorded_at"], e["node"], e["sha256"])):
            winner.setdefault(e["key"], e)
        runs = sorted((e for e in es if e["kind"] == "run"), key=lambda e: (e["as_of"], e["recorded_at"], e["node"]))
        out, applied = [], set()
        for r in runs:
            keys = [k for k in r["inputs"] if k in winner and k not in applied]
            applied.update(keys)
            out.append((r["id"], r["as_of"],
                        [self.file(winner[k]) for k in sorted(keys) if winner[k]["kind"] == "batch"],
                        [self.file(winner[k]) for k in sorted(keys) if winner[k]["kind"] == "decisions"]))
        return out

    def clock(self):
        runs = [e["as_of"] for e in self.entries() if e["kind"] == "run"]
        return max(runs) if runs else None

    def replay(self, state, consolidate="pipeline/consolidate.py", runner=None, log=print):
        """Bring state up to the ledger. Applies only the runs it lacks when the ledger only grew at the end;
        rebuilds from nothing when a merge put runs before ones already applied. Returns runs applied."""
        side = state + ".runs.json"
        done = json.load(open(side)) if os.path.exists(side) and os.path.exists(state) else []
        plan = self.plan()
        ids = [p[0] for p in plan]
        if ids[:len(done)] != done:
            log(f"ledger: {len(plan)} runs, merged history changed: rebuilding the state from the ledger")
            for f in (state, side):
                if os.path.exists(f):
                    os.remove(f)
            done = []
        todo = plan[len(done):]
        run = runner or (lambda args: subprocess.run([sys.executable, *args], check=True, capture_output=True))
        for rid, as_of, batches, decisions in todo:
            run([consolidate, "--state", state, "--as-of", as_of, *[a for b in batches for a in ("--batch", b)],
                 *[a for d in decisions for a in ("--decisions", d)]])
            done.append(rid)
            json.dump(done, open(side, "w"))
        return len(todo)
