"""Stitch the overview and the six step figures into one tall SVG (adis_full_flow.svg): the overview with step
numbers on its boxes, then steps 1-6, each joined to the next by what it hands over. For talking through the whole
flow on screen. Rerun after make_step_figures.py or an overview edit; render the PNG with render_figures.ps1.

Usage:  python docs/figures/make_full_flow.py
"""

import os
import re
from xml.sax.saxutils import escape

DIR = os.path.dirname(os.path.abspath(__file__))
W, H, BAND = 1920, 1080, 150
STEPS = ["adis_step1_georeference", "adis_step2_detect", "adis_step3_measure_map", "adis_step4_consolidate",
         "adis_step5_deliver", "adis_step6_prioritize"]
HANDOFFS = ["Drone imagery: a single photo or a survey photo set",
            "Georeferenced image (GeoTIFF): pixels + map position + scale",
            "Class map + confidence map",
            "Reports + coverage area, one shared format",
            "Obstacle table + review queue (reviewer decisions come back to step 4)",
            "Obstacles on the map, for the clearing order"]
# step number -> (x, y) of its badge on the overview, top-right corner of the box it belongs to
BADGES = {1: (770, 255), 2: (1160, 255), 3: (1550, 255), 4: (660, 760), 5: (1380, 742), 6: (1380, 810)}


def inner(path, prefix):
    """The figure's content with its class names and ids prefixed, so the stitched styles don't collide."""
    svg = open(os.path.join(DIR, path), encoding="utf-8").read()
    body = svg[svg.index(">", svg.index("<svg")) + 1:svg.rindex("</svg>")]
    classes = set(re.findall(r'class="([\w-]+)"', body))
    for c in sorted(classes, key=len, reverse=True):
        body = re.sub(rf'class="{c}"', f'class="{prefix}{c}"', body)
        body = re.sub(rf"\.{c}(?=[\s{{,])", f".{prefix}{c}", body)
    body = re.sub(r'id="(\w+)"', rf'id="{prefix}\1"', body)
    body = re.sub(r"url\(#(\w+)\)", rf"url(#{prefix}\1)", body)
    return body


def badge(x, y, n):
    return (f'<circle cx="{x}" cy="{y}" r="19" fill="#1F2933"/>'
            f'<text x="{x}" y="{y + 7}" text-anchor="middle" style="font-size:19px;font-weight:700;fill:#FFFFFF">{n}</text>')


def band(y, n, label):
    mid = W / 2
    return (f'<rect x="0" y="{y}" width="{W}" height="{BAND}" fill="#F1F4F8"/>'
            f'<line x1="{mid}" y1="{y + 14}" x2="{mid}" y2="{y + BAND - 18}" stroke="#2563EB" stroke-width="4" marker-end="url(#flow-a)"/>'
            f'<text x="{mid + 30}" y="{y + 62}" style="font-size:18px;font-weight:700;fill:#2563EB;letter-spacing:2px">INTO STEP {n}</text>'
            f'<text x="{mid + 30}" y="{y + 94}" style="font-size:24px;fill:#1F2933">{escape(label)}</text>')


def main():
    total = H + len(STEPS) * (BAND + H)
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {total}" width="{W}" height="{total}">',
           '<defs><marker id="flow-a" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" markerHeight="5" orient="auto">'
           '<path d="M0 0 L10 5 L0 10 z" fill="#2563EB"/></marker></defs>',
           f'<rect width="{W}" height="{total}" fill="#FFFFFF"/>',
           f'<g>{inner("adis_workflow.svg", "ov-")}', *[badge(x, y, n) for n, (x, y) in BADGES.items()], "</g>"]
    y = H
    for n, (name, label) in enumerate(zip(STEPS, HANDOFFS), start=1):
        out.append(band(y, n, label))
        y += BAND
        out.append(f'<g transform="translate(0 {y})">{inner(name + ".svg", f"s{n}-")}</g>')
        y += H
    out.append("</svg>")
    open(os.path.join(DIR, "adis_full_flow.svg"), "w", encoding="utf-8").write("\n".join(out))
    print(f"adis_full_flow.svg: {W} x {total}")


if __name__ == "__main__":
    main()
