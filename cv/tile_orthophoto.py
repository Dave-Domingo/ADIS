"""V-2 Tiling: cut a GeoTIFF orthophoto into fixed-size BGR tiles + tile_manifest.csv.

Contract (docs/stage_contracts.md §4.3):
  tile_manifest.csv: tile_id, source_raster_id, x_off, y_off, width, height, valid_fraction, path
  - Tiles are exactly TILE x TILE px so the ESP model reader's letterbox step is a no-op.
  - Edge tiles are zero-padded; width/height record the real (unpadded) content size.
  - Bands 1-3 only (alpha dropped), written in BGR order to match ESP's BGR2RGB step.

Usage:
  python tile_orthophoto.py <orthophoto.tif> <out_dir> [--tile 640] [--overlap 128] [--min-valid 0.05]
"""

import argparse
import csv
import os

import cv2
import numpy as np
import rasterio
from rasterio.windows import Window


def tile_starts(size, tile, stride):
    """Start offsets covering [0, size) with the last tile flush to the edge when possible."""
    if size <= tile:
        return [0]
    starts = list(range(0, size - tile, stride))
    starts.append(size - tile)
    return starts


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("raster")
    ap.add_argument("out_dir")
    ap.add_argument("--tile", type=int, default=640)
    ap.add_argument("--overlap", type=int, default=128,
                    help="Pixels shared between neighbouring tiles so edge objects appear whole in one tile")
    ap.add_argument("--min-valid", type=float, default=0.05,
                    help="Skip tiles whose valid (non-alpha) pixel fraction is below this")
    ap.add_argument("--raster-id", help="Identifier stored in the manifest (default: file path)")
    args = ap.parse_args()

    tiles_dir = os.path.join(args.out_dir, "tiles")
    os.makedirs(tiles_dir, exist_ok=True)
    raster_id = args.raster_id or args.raster.replace("\\", "/")
    stride = args.tile - args.overlap

    rows, skipped = [], 0
    with rasterio.open(args.raster) as ds:
        if ds.count < 3:
            raise SystemExit(f"Expected >= 3 bands (RGB[A]), found {ds.count}")
        has_alpha = ds.count >= 4
        tile_id = 0
        for y0 in tile_starts(ds.height, args.tile, stride):
            for x0 in tile_starts(ds.width, args.tile, stride):
                w = min(args.tile, ds.width - x0)
                h = min(args.tile, ds.height - y0)
                win = Window(x0, y0, w, h)
                rgb = ds.read([1, 2, 3], window=win)  # (3, h, w)
                if has_alpha:
                    valid = ds.read(4, window=win) > 0
                else:
                    valid = ds.read_masks(1, window=win) > 0
                valid_fraction = float(valid.mean())
                if valid_fraction < args.min_valid:
                    skipped += 1
                    continue

                tile = np.zeros((args.tile, args.tile, 3), dtype=np.uint8)
                tile[:h, :w] = np.transpose(rgb, (1, 2, 0))
                tile[:h, :w][~valid] = 0  # blank out-of-survey pixels
                path = os.path.join(tiles_dir, f"tile_{tile_id:05d}.png")
                cv2.imwrite(path, cv2.cvtColor(tile, cv2.COLOR_RGB2BGR))

                rows.append({"tile_id": tile_id, "source_raster_id": raster_id,
                             "x_off": x0, "y_off": y0, "width": w, "height": h,
                             "valid_fraction": round(valid_fraction, 4),
                             "path": os.path.relpath(path, args.out_dir).replace("\\", "/")})
                tile_id += 1

    manifest = os.path.join(args.out_dir, "tile_manifest.csv")
    with open(manifest, "w", newline="") as f:
        wr = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        wr.writeheader()
        wr.writerows(rows)
    print(f"{len(rows)} tiles written ({skipped} skipped below {args.min_valid:.0%} valid) -> {manifest}")


if __name__ == "__main__":
    main()
