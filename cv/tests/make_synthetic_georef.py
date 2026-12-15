"""TEST FIXTURE: give a raw RescueNet frame placeholder georeferencing so it can run through the full
orthophoto pipeline (tile -> score -> stitch -> V-4 features). Coordinates are SYNTHETIC (not the real
location); only the geometry relationships are meaningful. Also writes the hand label as a matching
GeoTIFF so V-4 output can be checked against ground truth.

Usage: python make_synthetic_georef.py <image.jpg> <label.png> <out_dir> [--cell 0.02] [--origin X Y] [--epsg 32615]
"""

import argparse
import os

import cv2
import numpy as np
import rasterio
from rasterio.transform import from_origin


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("image"); ap.add_argument("label"); ap.add_argument("out_dir")
    ap.add_argument("--cell", type=float, default=0.02)
    ap.add_argument("--origin", type=float, nargs=2, default=[576000.0, 5188000.0], help="upper-left x y (synthetic)")
    ap.add_argument("--epsg", type=int, default=32615, help="CRS of the origin (default UTM 15N)")
    a = ap.parse_args()
    os.makedirs(a.out_dir, exist_ok=True)
    rgb = cv2.cvtColor(cv2.imread(a.image), cv2.COLOR_BGR2RGB)
    lab = cv2.imread(a.label, cv2.IMREAD_UNCHANGED)
    lab = lab[..., 0] if lab.ndim == 3 else lab
    h, w = rgb.shape[:2]
    prof = dict(driver="GTiff", height=h, width=w, crs=f"EPSG:{a.epsg}",
                transform=from_origin(a.origin[0], a.origin[1], a.cell, a.cell), compress="deflate")
    name = os.path.splitext(os.path.basename(a.image))[0]
    with rasterio.open(os.path.join(a.out_dir, f"{name}_synthetic_ortho.tif"), "w", count=4, dtype="uint8", **prof) as d:
        d.write(np.transpose(rgb, (2, 0, 1)), [1, 2, 3]); d.write(np.full((h, w), 255, np.uint8), 4)
    with rasterio.open(os.path.join(a.out_dir, f"{name}_label.tif"), "w", count=1, dtype="uint8", **prof) as d:
        d.write(lab, 1)
    print(f"wrote synthetic orthophoto + label for {name}: {w}x{h} px at {a.cell} m (SYNTHETIC location)")


if __name__ == "__main__":
    main()
