"""Validate a GeoTIFF against the ADIS photogrammetry output contract.

Runs inside the opendronemap/odm container (which ships GDAL's Python
bindings), so no local GDAL install is required:

    docker run --rm --entrypoint python3 \
        -v <scripts_dir>:/scripts:ro -v <data_dir>:/data:ro \
        opendronemap/odm /scripts/validate_geotiff.py /data/odm_orthophoto.tif \
        --json-out /data/raster_contract.json

Exit code 0 = PASS (warnings allowed), 1 = REJECT, 2 = usage/open error.
Pass --strict to reject on warnings too (i.e. require projected meters).

Contract (see README.md):
  REJECT if spatial reference unknown, map units unknown, cell size missing
  or meaningless (e.g. 1 x 1 arbitrary units), or no valid geotransform.
  WARN   if CRS is not projected, units are not meters, or the raster is
  rotated (non north-up), since tiling (cv/tile_orthophoto.py) expects projected meters.
"""

import argparse
import json
import sys

from osgeo import gdal, osr

gdal.UseExceptions()

IDENTITY_GT = (0.0, 1.0, 0.0, 0.0, 0.0, 1.0)
# Plausible drone-orthophoto ground resolution in meters (0.5 mm .. 5 m).
PLAUSIBLE_GSD_M = (0.0005, 5.0)


def validate(path):
    errors, warnings = [], []
    ds = gdal.Open(path)

    width, height = ds.RasterXSize, ds.RasterYSize
    if width <= 0 or height <= 0:
        errors.append(f"Invalid raster dimensions {width} x {height}")

    # --- Coordinate reference system ---------------------------------------
    srs = ds.GetSpatialRef()
    crs = {"name": None, "epsg": None, "type": None,
           "linear_units": None, "linear_units_to_meters": None, "wkt": None}
    if srs is None or not srs.ExportToWkt():
        errors.append("Spatial reference is unknown (no CRS in file)")
    else:
        srs.AutoIdentifyEPSG()
        crs["wkt"] = srs.ExportToWkt()
        crs["name"] = srs.GetName()
        crs["epsg"] = srs.GetAuthorityCode(None)
        if srs.IsProjected():
            crs["type"] = "Projected"
            unit_name = srs.GetLinearUnitsName()
            unit_factor = srs.GetLinearUnits()
            crs["linear_units"] = unit_name
            crs["linear_units_to_meters"] = unit_factor
            if not unit_name or unit_factor <= 0:
                errors.append("Map units are unknown")
            elif abs(unit_factor - 1.0) > 1e-9:
                warnings.append(f"Linear units are '{unit_name}', not meters")
        elif srs.IsGeographic():
            crs["type"] = "Geographic"
            crs["linear_units"] = srs.GetAngularUnitsName()
            warnings.append("CRS is geographic (degrees); projected CRS in meters is preferred")
        else:
            crs["type"] = "Local/Unknown"
            errors.append("CRS is neither projected nor geographic; map units are unknown")

    # --- Geotransform / cell size ------------------------------------------
    gt = ds.GetGeoTransform(can_return_null=True)
    cell_x = cell_y = None
    extent = None
    if gt is None or tuple(gt) == IDENTITY_GT:
        errors.append("No valid geotransform (missing or identity 1x1 pixel grid)")
    else:
        origin_x, px_w, rot_x, origin_y, rot_y, px_h = gt
        cell_x, cell_y = abs(px_w), abs(px_h)
        if cell_x == 0 or cell_y == 0:
            errors.append("Cell size is zero")
        if rot_x != 0 or rot_y != 0:
            warnings.append("Raster is rotated (non north-up geotransform)")
        if px_h > 0:
            warnings.append("Positive Y pixel size (south-up raster)")

        corners_x = [origin_x + c * px_w + r * rot_x for c in (0, width) for r in (0, height)]
        corners_y = [origin_y + c * rot_y + r * px_h for c in (0, width) for r in (0, height)]
        extent = {"xmin": min(corners_x), "ymin": min(corners_y),
                  "xmax": max(corners_x), "ymax": max(corners_y)}

        if crs["type"] == "Projected" and crs["linear_units_to_meters"]:
            gsd_m = cell_x * crs["linear_units_to_meters"]
            lo, hi = PLAUSIBLE_GSD_M
            if not (lo <= gsd_m <= hi):
                warnings.append(f"Cell size {gsd_m:.4f} m is outside the plausible drone range "
                                f"{lo}-{hi} m; check orthorectification")

    # Orthorectification can't be proven from metadata alone; a projected,
    # north-up grid with plausible ground cell size is the evidence we record.
    record = {
        "source": path,
        "status": "REJECT" if errors else "PASS",
        "errors": errors,
        "warnings": warnings,
        "driver": ds.GetDriver().ShortName,
        "width_px": width,
        "height_px": height,
        "band_count": ds.RasterCount,
        "crs": crs,
        "cell_size_x": cell_x,
        "cell_size_y": cell_y,
        "geotransform": list(gt) if gt else None,
        "extent": extent,
        "nodata": ds.GetRasterBand(1).GetNoDataValue() if ds.RasterCount else None,
    }
    return record


def print_summary(r):
    crs = r["crs"]
    print(f"File:          {r['source']}")
    print(f"Status:        {r['status']}")
    print(f"CRS:           {crs['name']} (EPSG:{crs['epsg']})")
    print(f"Type:          {crs['type']}")
    print(f"Linear units:  {crs['linear_units']}")
    print(f"Cell Size X:   {r['cell_size_x']}")
    print(f"Cell Size Y:   {r['cell_size_y']}")
    print(f"Width:         {r['width_px']:,} px")
    print(f"Height:        {r['height_px']:,} px")
    print(f"Bands:         {r['band_count']}")
    if r["extent"]:
        e = r["extent"]
        print(f"Extent:        XMin {e['xmin']:.3f}  YMin {e['ymin']:.3f}")
        print(f"               XMax {e['xmax']:.3f}  YMax {e['ymax']:.3f}")
    print(f"Geotransform:  {r['geotransform']}")
    for w in r["warnings"]:
        print(f"WARN:  {w}")
    for e in r["errors"]:
        print(f"ERROR: {e}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("raster")
    ap.add_argument("--json-out", help="Write the raster contract record to this path")
    ap.add_argument("--strict", action="store_true",
                    help="Treat warnings (non-projected, non-meter, rotated) as rejections")
    args = ap.parse_args()

    try:
        record = validate(args.raster)
    except RuntimeError as exc:
        print(f"ERROR: could not open raster: {exc}", file=sys.stderr)
        return 2

    if args.strict and record["warnings"]:
        record["errors"] += [f"(strict) {w}" for w in record["warnings"]]
        record["warnings"] = []
        record["status"] = "REJECT"

    print_summary(record)
    if args.json_out:
        with open(args.json_out, "w") as f:
            json.dump(record, f, indent=2)
        print(f"Contract record written to {args.json_out}")
    return 1 if record["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
