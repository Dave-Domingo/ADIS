"""Generate the ADIS per-step figures (inputs -> process -> outputs), one SVG per step, same style as
adis_workflow.svg. Edit STEPS below and rerun; render PNGs with render_figures.ps1.

Usage:  python docs/figures/make_step_figures.py
"""

import os
from xml.sax.saxutils import escape

OUT = os.path.dirname(os.path.abspath(__file__))
NAMES = ["Georeference", "Detect", "Measure & map", "Consolidate", "Deliver", "Prioritize"]

STEPS = [
    {"title": "Georeference", "purpose": "Turn drone photos into an image with a known map position and ground scale.",
     "inputs": [("Single photo · fast lane", "JPEG + drone metadata: GPS, altitude, camera angle, heading"),
                ("Photo set · survey lane", "Overlapping photos from a lawn-mower flight"),
                ("Georeferenced image", "A GeoTIFF from another source passes through")],
     "process": [("Drop in the inbox", "The folder picks the lane (fast or survey) · photos whose scale can't be measured are set aside"),
                 ("SPLIT", [("Fast lane", "One photo: scale from altitude + camera, position from GPS, rotated north-up, resampled to 2 cm"),
                            ("Survey lane", "Photo set: OpenDroneMap stitches an orthomosaic at ~2 cm per pixel")]),
                 ("Validate", "Map projection, pixel size, north-up orientation, coverage")],
     "outputs": [("Georeferenced image", "GeoTIFF: pixels + map position + scale"),
                 ("Provenance", "Lane, source fingerprint, scale, location error"),
                 ("Original photos", "Kept unchanged as evidence")],
     "offline": "Field laptop: ADIS inbox → fast-lane georeferencing (single photo) or OpenDroneMap (survey)", "connected": "Field laptop (photogrammetry needs no cloud)"},
    {"title": "Detect", "purpose": "Label every pixel: blocked road, clear road, vehicle, and eight other classes.",
     "inputs": [("Georeferenced image", "GeoTIFF from step 1"),
                ("Champion model", "SegFormer-B2 ONNX, 55 MB: from SAS Model Manager (connected) or a local copy (offline)")],
     "process": [("Tile", "1024 px tiles with 256 px overlap, so nothing is cut at an edge"),
                 ("Score each tile", "11 classes per pixel, trained on post-hurricane drone imagery"),
                 ("Lean toward safety", "Threshold tuned so fewer blocked roads are called clear"),
                 ("Stitch", "Tiles merged back onto the map grid")],
     "outputs": [("Class map", "One class per pixel, georeferenced"),
                 ("Confidence map", "How sure the model is, per pixel")],
     "offline": "Field laptop: ONNX Runtime (GPU or CPU)", "connected": "ADIS process batch on SAS Cloud Analytic Services, model from SAS Model Manager · way ahead: live scoring in SAS Event Stream Processing"},
    {"title": "Measure & map", "purpose": "Turn flagged pixels into obstacles with a shape, a size and a location.",
     "inputs": [("Class map + confidence map", "From step 2"),
                ("Road centrelines", "OpenStreetMap or a local road file"),
                ("Capture time", "From the photos or the flight log")],
     "process": [("Group pixels", "Connected areas of each obstacle class become one candidate"),
                 ("Outline and measure", "Footprint polygon + point · size in m² from the image scale"),
                 ("Keep road obstacles", "Within 5 m of a drivable road · parking lots and footpaths dropped"),
                 ("Attach evidence", "Type, confidence, location error, time, model version, source image")],
     "outputs": [("Reports", "One per obstacle: point + footprint + evidence"),
                 ("Coverage area", "Where the flight looked · a clean pass clears old ones"),
                 ("Filtered-out features", "Kept for audit")],
     "offline": "Field laptop: ADIS Python", "connected": "ADIS process batch: SAS Cloud Analytic Services (gateway action set), launched from SAS Studio"},
    {"title": "Consolidate", "purpose": "Keep one current record per obstacle as reports keep arriving.",
     "inputs": [("New reports + coverage", "From step 3 · the same format future voice, text and sensor channels will use"),
                ("Reviewer decisions", "Verify, reject or correct the type, from the QGIS review panel"),
                ("Ledger", "Every flight and decision recorded once · the same on the laptop and in SAS")],
     "process": [("Replay the ledger", "In time order, so every node reaches the same obstacle table"),
                 ("Apply reviewer decisions", "Human decisions always come first"),
                 ("Match or create", "Same type, within location error, still current → merge"),
                 ("Update confidence", "Combined across sightings · fades as evidence ages"),
                 ("Set status", "≥ 0.95 EOC map · 0.50–0.95 review queue · lower: held"),
                 ("Clear and expire", "A clean later pass closes it · stale ones expire · safety-critical never auto-closed")],
     "outputs": [("Obstacle table", "One record per obstacle, always current · identical offline and online"),
                 ("Review queue", "Uncertain obstacles for a human decision"),
                 ("Audit trail", "Every change, with its reason")],
     "offline": "Field laptop: ADIS Python", "connected": "ADIS process batch: SAS Cloud Analytic Services (gateway action set) · obstacle tables in CAS · ledger synced through SAS Viya content"},
    {"title": "Deliver", "purpose": "One CSV package that any map or dashboard can read.",
     "inputs": [("Obstacle table", "From step 4"),
                ("Reports + audit trail", "Evidence behind every obstacle")],
     "process": [("Export the CSV package", "Obstacles, reports and events as CSV, with latitude/longitude + outline"),
                 ("Derive map formats", "GeoJSON, GeoPackage, shapefile"),
                 ("Publish", "SAS Cloud Analytic Services table · files the GIS reloads on its own")],
     "outputs": [("EOC map", "SAS Visual Analytics (connected) · QGIS or ArcGIS (offline)"),
                 ("Review panel", "In QGIS: a list to verify, reject or correct · decisions return to step 4"),
                 ("Shared obstacle table", "In SAS Cloud Analytic Services, for prioritization and dashboards")],
     "offline": "Field laptop: CSV / GeoJSON files → QGIS (auto-reload + review panel) or ArcGIS", "connected": "SAS Cloud Analytic Services table → SAS Visual Analytics"},
    {"title": "Prioritize", "purpose": "Rank which obstacle to clear first by its effect on emergency response.",
     "inputs": [("Obstacles on the map", "Active and verified only, from the obstacle table"),
                ("Road network", "OpenStreetMap roads with travel times, prepared on the laptop"),
                ("Emergency facilities", "Hospitals, fire and EMS stations")],
     "process": [("Snap to roads", "Each obstacle to its road segment (within 25 m)"),
                 ("Apply obstacles", "Blocked segments closed · partly blocked ones slowed 3×"),
                 ("Measure response", "Shortest time from the nearest facility to every intersection"),
                 ("Score each obstacle", "Its impact on its own → priority score 0–100"),
                 ("Plan the clearing order", "Repeatedly pick the obstacle whose clearing helps most")],
     "outputs": [("Clearing priority list", "Which road first, second, third"),
                 ("Priority scores", "Back in the obstacle table: map + review order"),
                 ("Recovery curve", "Response time as each obstacle is cleared")],
     "offline": "Field laptop: networkx (same method)", "connected": "SAS Optimization: optNetwork action set in SAS Cloud Analytic Services"},
]

CSS = """
text { font-family: "Segoe UI", Inter, Helvetica, Arial, sans-serif; fill: #1F2933; }
.t { font-size: 24px; font-weight: 600; }
.s { font-size: 17px; fill: #616E7C; }
.lab { font-size: 16px; fill: #A3ACB9; letter-spacing: 2px; }
.in { fill: #FFFFFF; stroke: #2563EB; stroke-width: 2.5; }
.pr { fill: #FFFFFF; stroke: #C5D3F5; stroke-width: 2; }
.out { fill: #EFF4FF; stroke: #2563EB; stroke-width: 2.5; }
.ln { stroke: #2563EB; stroke-width: 3; fill: none; }
"""


def wrap(text, chars):
    words, lines, cur = text.split(), [], ""
    for w in words:
        if cur and len(cur) + 1 + len(w) > chars:
            lines.append(cur); cur = w
        else:
            cur = f"{cur} {w}".strip()
    return lines + ([cur] if cur else [])


def badge(cx, cy, label):
    return (f'<circle cx="{cx}" cy="{cy:.0f}" r="15" fill="#2563EB"/>'
            f'<text x="{cx}" y="{cy + 6:.0f}" text-anchor="middle" style="font-size:{15 if len(label) > 1 else 16}px;'
            f'font-weight:700;fill:#FFFFFF">{label}</text>')


def cards(items, x, w, chars, cls, numbered=False, top=270, bottom=900, gap=18):
    """Stack cards vertically. An item ("SPLIT", [(t, d), (t, d)]) draws two alternative cards side by side
    with an OR between them (numbered Na / Nb), so alternatives never read as sequential steps."""
    half = (w - 56) // 2
    blocks = []
    for t, d in items:
        if t == "SPLIT":
            alts = [(at, wrap(ad, int(chars * (half - 58) / (w - 58)))) for at, ad in d]
            blocks.append(("SPLIT", alts, 62 + 24 * max(len(l) for _, l in alts)))
        else:
            lines = wrap(d, chars)
            blocks.append((t, lines, 62 + 24 * len(lines)))
    total = sum(h for *_, h in blocks) + gap * (len(blocks) - 1)
    y = top + max(0, (bottom - top - total) / 2)
    svg, centers = [], []
    for i, (title, body, h) in enumerate(blocks):
        if title == "SPLIT":
            for j, (at, lines) in enumerate(body):
                bx = x + j * (half + 56)
                svg.append(f'<rect class="{cls}" x="{bx}" y="{y:.0f}" width="{half}" height="{h}" rx="14"/>')
                svg.append(badge(bx + 30, y + 34, f"{i + 1}{'ab'[j]}"))
                svg.append(f'<text x="{bx + 58}" y="{y + 42:.0f}" class="t">{escape(at)}</text>')
                for k, line in enumerate(lines):
                    svg.append(f'<text x="{bx + 58}" y="{y + 70 + 24 * k:.0f}" class="s">{escape(line)}</text>')
            ox = x + half + 28
            svg.append(f'<rect x="{ox - 22}" y="{y + h / 2 - 15:.0f}" width="44" height="30" rx="15" fill="#1F2933"/>'
                       f'<text x="{ox}" y="{y + h / 2 + 6:.0f}" text-anchor="middle" style="font-size:15px;font-weight:700;fill:#FFFFFF">OR</text>')
        else:
            svg.append(f'<rect class="{cls}" x="{x}" y="{y:.0f}" width="{w}" height="{h}" rx="14"/>')
            tx = x + 24
            if numbered:
                svg.append(badge(x + 30, y + 34, str(i + 1)))
                tx = x + 58
            svg.append(f'<text x="{tx}" y="{y + 42:.0f}" class="t">{escape(title)}</text>')
            for k, line in enumerate(body):
                svg.append(f'<text x="{tx}" y="{y + 70 + 24 * k:.0f}" class="s">{escape(line)}</text>')
        centers.append(y + h / 2)
        y += h + gap
    return svg, centers


def figure(n, st):
    s = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1920 1080" width="1920" height="1080">',
         '<defs><marker id="a" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="9" markerHeight="9" orient="auto">'
         '<path d="M0 0 L10 5 L0 10 z" fill="#2563EB"/></marker>', f'<style>{CSS}</style></defs>',
         '<rect width="1920" height="1080" fill="#FFFFFF"/>',
         f'<text x="80" y="96" style="font-size:22px;font-weight:700;fill:#2563EB">ADIS · STEP {n} OF 6</text>',
         f'<text x="80" y="150" style="font-size:44px;font-weight:700">{escape(st["title"])}</text>',
         f'<text x="80" y="192" class="s" style="font-size:22px">{escape(st["purpose"])}</text>']
    # step tracker
    x = 1840
    for i in reversed(range(6)):
        name = NAMES[i]
        w = 22 + 10.5 * len(name)
        x -= w
        on = i == n - 1
        s.append(f'<rect x="{x:.0f}" y="72" width="{w:.0f}" height="34" rx="17" fill="{"#2563EB" if on else "#F1F4F8"}"/>'
                 f'<text x="{x + w / 2:.0f}" y="95" text-anchor="middle" style="font-size:16px;font-weight:600;'
                 f'fill:{"#FFFFFF" if on else "#8A94A3"}">{escape(name)}</text>')
        x -= 8
    s += ['<text x="80" y="252" class="lab">INPUTS</text>', '<text x="660" y="252" class="lab">PROCESS</text>',
          '<text x="1400" y="252" class="lab">OUTPUTS</text>']
    a, ac = cards(st["inputs"], 80, 460, 54, "in")
    b, bc = cards(st["process"], 660, 620, 70, "pr", numbered=True)
    c, cc = cards(st["outputs"], 1400, 440, 50, "out")
    s += a + b + c
    mid = (min(bc) + max(bc)) / 2
    for ys in ac:
        s.append(f'<path class="ln" d="M540 {ys:.0f} H 600 V {mid:.0f} H 652" marker-end="url(#a)"/>')
    for ys in cc:
        s.append(f'<path class="ln" d="M1280 {mid:.0f} H 1340 V {ys:.0f} H 1392" marker-end="url(#a)"/>')
    s += ['<line x1="80" y1="944" x2="1840" y2="944" stroke="#E4E7EB" stroke-width="2"/>',
          f'<text x="80" y="986" class="s"><tspan style="font-weight:600;fill:#1F2933">Offline:</tspan> {escape(st["offline"])}</text>',
          f'<text x="80" y="1020" class="s"><tspan style="font-weight:600;fill:#1F2933">Connected:</tspan> {escape(st["connected"])}</text>',
          '</svg>']
    return "\n".join(s)


for n, st in enumerate(STEPS, start=1):
    fn = os.path.join(OUT, f"adis_step{n}_{st['title'].lower().replace(' & ', '_').replace(' ', '_')}.svg")
    open(fn, "w", encoding="utf-8").write(figure(n, st))
    print(os.path.basename(fn))
