"""ADIS review panel: the human review gate, docked in QGIS. The project macro opens it with the project.

A reviewer works the review queue as a list, most at stake first (the response minutes a blockage would add if it is
real, from network/offline_priority.py), or by confidence or age. Clicking an item zooms the map to it and shows the
photo crop with the model's outline, what was detected, where it sits (street, routes, facilities) and what is at
stake. Verify / Reject / Correct the type (each with an optional note) or Skip; the next item comes up. Apply runs
ADIS (gis/eoc_demo.py apply) and the map, routes, clearing order and this list update on their own.

The panel never writes the ADIS state or the package: each decision is one appended row in decisions/pending.csv,
which the next ADIS run takes whole and applies under the ADIS lock (the inbox's runs too). Until then a decision can
be undone. The panel also shows what the drone inbox (pipeline/adis_inbox.py) is doing, and puts the imagery the
inbox scored on the map.

Keys in the list: V verify, R reject, C correct, S skip.
"""

import csv
import datetime as dt
import glob
import json
import os

from qgis.PyQt.QtCore import QFileSystemWatcher, QProcess, QProcessEnvironment, QSettings, Qt, QTimer
from qgis.PyQt.QtGui import QColor, QKeySequence, QPixmap
from qgis.PyQt.QtWidgets import (QAbstractItemView, QComboBox, QDockWidget, QHBoxLayout, QHeaderView, QLabel,
                                 QLineEdit, QPushButton, QShortcut, QSizePolicy, QTableWidget, QTableWidgetItem,
                                 QVBoxLayout, QWidget)
from qgis.core import (QgsCoordinateTransform, QgsGeometry, QgsProject, QgsRasterLayer, QgsRectangle,
                       QgsVectorLayer)

TYPES = [("road_blocked", "Road blocked"), ("vehicle_on_road", "Vehicle on road"), ("road_flooded", "Road flooded"),
         ("road_damaged", "Road damaged"), ("structure_on_road", "Structure on road"),
         ("hazard_power_line", "Downed power line"), ("other", "Other")]
SORTS = ["Most at stake first", "Highest confidence first", "Oldest first"]
FIELDS = ["obstacle_id", "decision", "corrected_type", "reviewer", "decided_at", "note"]
DECIDED = {"verify": ("Verified", "#1b5e20"), "reject": ("Rejected", "#8b0000"), "correct": ("Corrected", "#0d47a1")}
INBOX_LAYER = "Drone imagery · inbox flights (SIMULATED metadata)"
_panel = {}


def start(iface, root):
    stop()
    p = ReviewPanel(iface, root)
    iface.addDockWidget(Qt.RightDockWidgetArea, p)
    _panel["p"] = p


def stop():
    p = _panel.pop("p", None)
    if p is not None:
        p.iface.removeDockWidget(p)
        p.deleteLater()


class ReviewPanel(QDockWidget):
    def __init__(self, iface, root):
        super().__init__("ADIS review")
        self.setObjectName("ADISReviewPanel")
        self.setMinimumWidth(560)
        self.iface, self.root = iface, root
        self.home = QgsProject.instance().homePath()
        self.pkg = os.path.join(self.home, "package")
        self.journal = os.path.join(self.home, "decisions", "pending.csv")
        self.items, self.pending, self.proc, self.inbox_mtime = [], {}, None, 0

        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)
        self.inbox = QLabel()
        self.inbox.setWordWrap(True)
        self.inbox.setStyleSheet("background:#14213d;color:white;padding:5px;border-radius:3px")
        lay.addWidget(self.inbox)
        top = QHBoxLayout()
        self.count = QLabel()
        self.count.setStyleSheet("font-weight:bold")
        top.addWidget(self.count, 1)
        self.sort = QComboBox()
        self.sort.addItems(SORTS)
        self.sort.currentIndexChanged.connect(self.fill)
        top.addWidget(self.sort)
        lay.addLayout(top)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["At stake", "Type", "Street", "On", "Conf", "Decision"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self.show_item)
        lay.addWidget(self.table, 2)

        self.photo = QLabel("Select an item")
        self.photo.setAlignment(Qt.AlignCenter)
        self.photo.setMinimumHeight(220)
        self.photo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.photo.setStyleSheet("background:#222;color:#aaa")
        lay.addWidget(self.photo, 3)
        self.detail = QLabel()
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(Qt.RichText)
        lay.addWidget(self.detail)

        self.note = QLineEdit()
        self.note.setPlaceholderText("Note (optional): what you saw, who you called...")
        lay.addWidget(self.note)
        row = QHBoxLayout()
        for text, color, slot in [("Verify  (V)", "#2e7d32", lambda: self.decide("verify")),
                                  ("Reject  (R)", "#c62828", lambda: self.decide("reject")),
                                  ("Skip  (S)", "#616161", self.next_item)]:
            b = QPushButton(text)
            b.setStyleSheet(f"background:{color};color:white;font-weight:bold;padding:6px")
            b.clicked.connect(slot)
            row.addWidget(b)
        lay.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(QLabel("Correct to"))
        self.ctype = QComboBox()
        for k, v in TYPES:
            self.ctype.addItem(v, k)
        row.addWidget(self.ctype, 1)
        b = QPushButton("Correct  (C)")
        b.setStyleSheet("background:#1565c0;color:white;font-weight:bold;padding:6px")
        b.clicked.connect(lambda: self.decide("correct"))
        row.addWidget(b)
        self.undo = QPushButton("Undo")
        self.undo.clicked.connect(self.undo_item)
        row.addWidget(self.undo)
        lay.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(QLabel("Reviewer"))
        self.reviewer = QLineEdit(QSettings().value("adis/reviewer", "EOC reviewer"))
        self.reviewer.editingFinished.connect(lambda: QSettings().setValue("adis/reviewer", self.reviewer.text()))
        row.addWidget(self.reviewer, 1)
        lay.addLayout(row)
        self.apply_btn = QPushButton()
        self.apply_btn.setStyleSheet("background:#14213d;color:white;font-weight:bold;padding:8px")
        self.apply_btn.clicked.connect(self.apply)
        lay.addWidget(self.apply_btn)
        self.msg = QLabel()
        self.msg.setWordWrap(True)
        lay.addWidget(self.msg)
        self.setWidget(w)

        for key, slot in [("V", lambda: self.decide("verify")), ("R", lambda: self.decide("reject")),
                          ("C", lambda: self.decide("correct")), ("S", self.next_item)]:
            sc = QShortcut(QKeySequence(key), self.table)
            sc.setContext(Qt.WidgetShortcut)
            sc.activated.connect(slot)

        # the package is rewritten by every ADIS run: reload once it settles
        self.reload_timer = QTimer(self, singleShot=True, interval=5000, timeout=self.load)
        stamp = os.path.join(self.pkg, "updated.txt")
        self.watch = QFileSystemWatcher([p for p in (stamp, self.pkg) if os.path.exists(p)], self)
        self.watch.fileChanged.connect(self.changed)
        self.watch.directoryChanged.connect(self.changed)
        self.poll = QTimer(self, interval=1000, timeout=self.inbox_status)
        self.poll.start()
        self.load()
        self.inbox_status()

    # ---- data ----

    def changed(self, *_):
        stamp = os.path.join(self.pkg, "updated.txt")
        if os.path.exists(stamp) and stamp not in self.watch.files():
            self.watch.addPath(stamp)
        self.reload_timer.start()

    def read_journal(self):
        out = {}
        if os.path.exists(self.journal):
            with open(self.journal, encoding="utf-8-sig") as f:
                for r in csv.DictReader(f):
                    out[r["obstacle_id"]] = r
        return out

    def load(self):
        lyr = QgsVectorLayer(f"{os.path.join(self.pkg, 'adis_package.gpkg')}|layername=review_context", "rc", "ogr")
        self.crs = lyr.crs()
        names = lyr.fields().names() if lyr.isValid() else []
        self.items = [dict(zip(names, f.attributes()), _geom=QgsGeometry(f.geometry()))
                      for f in lyr.getFeatures()] if lyr.isValid() else []
        self.pending = self.read_journal()
        self.fill()
        self.inbox_imagery()

    def fill(self):
        keep = self.current_id()
        k = self.sort.currentIndex()
        key = [lambda r: (-(r.get("if_confirmed_min") or 0), -(r.get("confidence") or 0)),
               lambda r: -(r.get("confidence") or 0),
               lambda r: str(r.get("last_seen") or "")][k]
        self.items.sort(key=key)
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.items))
        for i, r in enumerate(self.items):
            stake = r.get("if_confirmed_min") or 0
            on = ", ".join(x for x in (r.get("routes"), r.get("near_facilities")) if x)
            d = self.pending.get(r["obstacle_id"])
            cells = [f"+{stake:.0f} min" if stake >= 0.5 else "-", r.get("type_label") or "", r.get("street") or "",
                     on, f"{r.get('confidence') or 0:.2f}", DECIDED[d["decision"]][0] if d else ""]
            for j, c in enumerate(cells):
                it = QTableWidgetItem(str(c))
                if j == 0 and stake >= 10:
                    it.setForeground(QColor("#b71c1c"))
                if j == 5 and d:
                    it.setForeground(QColor(DECIDED[d["decision"]][1]))
                self.table.setItem(i, j, it)
        self.table.blockSignals(False)
        n = len(self.pending)
        self.count.setText(f"Review queue: {len(self.items)} waiting" + (f" · {n} decided" if n else ""))
        self.apply_btn.setText(f"Apply {n} decision{'s' if n != 1 else ''} → EOC map" if n else "No decisions to apply")
        self.apply_btn.setEnabled(bool(n) and self.proc is None)
        rows = [i for i, r in enumerate(self.items) if r["obstacle_id"] == keep]
        if rows or self.items:
            self.table.selectRow(rows[0] if rows else 0)
            self.show_item()  # the row number can stay the same while the item in it changes
        else:
            self.photo.setText("Nothing waiting for review")
            self.detail.setText("")

    def current(self):
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        return self.items[rows[0].row()] if rows and rows[0].row() < len(self.items) else None

    def current_id(self):
        c = self.current()
        return c["obstacle_id"] if c else None

    # ---- one item ----

    def show_item(self):
        r = self.current()
        if not r:
            return
        img = os.path.join(self.pkg, r.get("photo") or "")
        pm = QPixmap(img) if r.get("photo") and os.path.exists(img) else QPixmap()
        if pm.isNull():
            self.photo.setText("No drone photo of this one (reported, not imaged)")
        else:
            self.photo.setPixmap(pm.scaled(self.photo.width(), self.photo.height(), Qt.KeepAspectRatio,
                                           Qt.SmoothTransformation))
        stake, slow, cut = (r.get(k) or 0 for k in ("if_confirmed_min", "if_confirmed_slower", "if_confirmed_cut"))
        if stake >= 0.5:
            s = (f"<b>If it's real:</b> adds <b>{stake:.0f} min</b> to the city's total response time; "
                 f"{slow} intersection{'s' if slow != 1 else ''} get slower"
                 + (f", <b>{cut}</b> can't be reached at all" if cut else "") + ".")
        else:
            s = "<b>If it's real:</b> little effect on response times (another route covers it, or one is already blocked)."
        d = self.pending.get(r["obstacle_id"])
        dec = (f"<br><span style='color:{DECIDED[d['decision']][1]}'><b>{DECIDED[d['decision']][0]}</b>"
               + (f" as {dict(TYPES).get(d['corrected_type'], '')}" if d["decision"] == "correct" else "")
               + f" by {d['reviewer']}" + (f": {d['note']}" if d["note"] else "") + " (not applied yet)</span>") if d else ""
        where = ", ".join(x for x in (r.get("routes"), r.get("near_facilities")) if x)
        self.detail.setText(f"<b>{r.get('detected') or r.get('type_label')}</b><br>"
                            f"{r.get('street') or 'unnamed street'}" + (f" · <b>{where}</b>" if where else "") +
                            f"<br>Seen {r.get('reports')} time(s), last {r.get('last_seen')}<br>{s}{dec}")
        if r["obstacle_id"] == getattr(self, "shown_id", None):
            return  # same item after a reload: keep a half-typed note, the chosen type and the map where they are
        self.shown_id = r["obstacle_id"]
        self.note.setText(d["note"] if d else "")
        idx = self.ctype.findData(r.get("type"))
        if idx >= 0:
            self.ctype.setCurrentIndex(idx)
        self.zoom(r)

    def zoom(self, r):
        canvas = self.iface.mapCanvas()
        g = QgsGeometry(r["_geom"])
        g.transform(QgsCoordinateTransform(self.crs, canvas.mapSettings().destinationCrs(), QgsProject.instance()))
        p = g.asPoint()
        canvas.setExtent(QgsRectangle(p.x() - 90, p.y() - 60, p.x() + 90, p.y() + 60))
        canvas.refresh()
        canvas.flashGeometries([g], canvas.mapSettings().destinationCrs())

    def next_item(self):
        rows = self.table.selectionModel().selectedRows()
        start = rows[0].row() + 1 if rows else 0
        order = list(range(start, len(self.items))) + list(range(0, start))
        for i in order:
            if self.items[i]["obstacle_id"] not in self.pending:
                self.table.selectRow(i)
                return
        self.msg.setText("Every item has a decision: Apply sends them to the EOC map.")

    # ---- decisions: one appended row each; the next ADIS run applies them ----

    def decide(self, decision):
        r = self.current()
        if not r or self.proc is not None:
            return
        row = {"obstacle_id": r["obstacle_id"], "decision": decision,
               "corrected_type": self.ctype.currentData() if decision == "correct" else "",
               "reviewer": self.reviewer.text().strip() or "EOC reviewer", "decided_at": self.clock(),
               "note": self.note.text().strip()}
        os.makedirs(os.path.dirname(self.journal), exist_ok=True)
        new = not os.path.exists(self.journal)
        with open(self.journal, "a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, FIELDS)
            if new:
                w.writeheader()
            w.writerow(row)
        self.pending[r["obstacle_id"]] = row
        self.msg.setText(f"{DECIDED[decision][0]}: {r.get('type_label')} on {r.get('street')}. Apply when ready.")
        self.note.clear()
        self.fill()
        self.next_item()

    def undo_item(self):
        r = self.current()
        if not r or r["obstacle_id"] not in self.pending:
            return
        rows = [x for x in self.read_journal().values() if x["obstacle_id"] != r["obstacle_id"]]
        tmp = self.journal + ".tmp"
        with open(tmp, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, FIELDS)
            w.writeheader()
            w.writerows(rows)
        if os.path.exists(self.journal):
            os.replace(tmp, self.journal)
        else:  # an ADIS run took the file meanwhile: that decision is already applied
            os.remove(tmp)
            self.msg.setText("Too late to undo: ADIS already applied it.")
        self.pending = self.read_journal()
        self.fill()

    def clock(self):
        """Decisions are timed on the scenario clock the ADIS runs keep (clock.txt)."""
        c = os.path.join(self.home, "clock.txt")
        return open(c).read().strip() if os.path.exists(c) else dt.datetime.now(dt.timezone.utc).isoformat(
            timespec="seconds")

    def apply(self):
        if self.proc is not None or not self.pending:
            return
        self.proc = QProcess(self)
        self.proc.setWorkingDirectory(self.root)
        env = QProcessEnvironment.systemEnvironment()  # QGIS's own Python / GDAL / PROJ settings would leak into ADIS's
        path = os.pathsep.join(p for p in env.value("PATH").split(os.pathsep) if "qgis" not in p.lower())
        for k in env.keys():
            if "qgis" in env.value(k).lower() or k.upper().startswith(("PYTHON", "O4W_")):
                env.remove(k)
        env.insert("PATH", path)
        self.proc.setProcessEnvironment(env)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.finished.connect(self.applied)
        self.apply_btn.setEnabled(False)
        self.apply_btn.setText("ADIS is applying the decisions...")
        self.msg.setText("Consolidating, rewriting the package, re-ranking the clearing order...")
        self.proc.start(os.path.join(self.root, "cv", ".venv", "Scripts", "python.exe"),
                        [os.path.join("gis", "eoc_demo.py"), "apply"])

    def applied(self, code, _status):
        out = bytes(self.proc.readAll()).decode("utf-8", "ignore")
        self.proc = None
        line = next((x for x in out.splitlines() if x.startswith("package ->")), "")
        self.msg.setText("Applied: the map and this list reload in a few seconds." if code == 0 else
                         "ADIS run failed:\n" + out[-600:])
        if line:
            self.msg.setText(self.msg.text() + "\n" + line.split(": ", 1)[-1])
        self.load()

    # ---- the drone inbox ----

    def inbox_status(self):
        f = os.path.join(self.home, "inbox", "status.json")
        off = "Drone inbox: not running (double-click Start ADIS inbox.bat)"
        if not os.path.exists(f) or dt.datetime.now().timestamp() - os.path.getmtime(f) > 30:  # no heartbeat
            if self.inbox.text() != off:
                self.inbox.setText(off)
            self.inbox_mtime = 0
            return
        m = os.path.getmtime(f)
        if m == self.inbox_mtime:
            return
        self.inbox_mtime = m
        try:
            s = json.load(open(f, encoding="utf-8"))
        except (OSError, ValueError):
            return
        if s.get("state") == "working":
            lane = {"fast": "fast lane", "survey": "survey lane"}.get(s.get("lane"), "")
            self.inbox.setText(f"Drone inbox: <b>working</b> · {lane} · {s.get('step', '')}")
        elif s.get("state") == "waiting":
            self.inbox.setText(f"Drone inbox: waiting · {s.get('step', '')}")
        else:
            last = s.get("last", "")
            self.inbox.setText("Drone inbox: idle, watching for photos" +
                               (f"<br><small>Last: {last.split('  ', 1)[-1]}</small>" if last else ""))

    def inbox_imagery(self):
        """The inbox's 4 cm copies as one map layer (rebuilt when a run adds one)."""
        tifs = sorted(glob.glob(os.path.join(self.home, "imagery", "inbox", "*.tif")))
        proj = QgsProject.instance()
        have = proj.mapLayersByName(INBOX_LAYER)
        if not tifs:
            for lyr in have:
                proj.removeMapLayer(lyr.id())
            return
        from osgeo import gdal
        vrt = os.path.join(self.home, "imagery", "inbox.vrt")
        if have and getattr(self, "_vrt_n", None) == len(tifs):
            return
        gdal.BuildVRT(vrt, tifs, addAlpha=True).FlushCache()
        self._vrt_n = len(tifs)
        for lyr in have:
            proj.removeMapLayer(lyr.id())
        lyr = QgsRasterLayer(vrt, INBOX_LAYER)
        if not lyr.isValid():
            return
        proj.addMapLayer(lyr, False)
        grp = proj.layerTreeRoot().findGroup("Drone imagery")
        (grp or proj.layerTreeRoot()).insertLayer(0, lyr)
