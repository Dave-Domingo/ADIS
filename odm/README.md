# ODM photogrammetry stage

Turns drone photos into an orthorectified, georeferenced GeoTIFF using
OpenDroneMap (Docker) and checks it against the output contract below before
it goes to tiling (`cv/tile_orthophoto.py`).

```
drone photos ─► ODM (Docker) ─► odm_orthophoto.tif ─► validate_geotiff.py ─► raster_contract.json ─► cv/tile_orthophoto.py
```

## Requirements

- Docker Desktop. The build used 16 CPUs and about 15 GB of RAM for containers, as an example.
- Image: `opendronemap/odm:latest` (ODM 3.6.2, GDAL 3.11.1 bundled, so validation needs no local GDAL)
- Docs: https://docs.opendronemap.org/arguments/

## Running

1. Put photos in `datasets\<name>\images\` (at least 5 with overlap; ~70%+ front/side overlap recommended, and GPS EXIF so the output is georeferenced).
2. From `odm\scripts\`:

```powershell
.\run_odm.ps1 -Dataset smoke_test -Fast          # quick orthophoto-only pass
.\run_odm.ps1 -Dataset site_a -ResolutionCm 2.5  # full pipeline, 2.5 cm/px target
.\run_odm.ps1 -Dataset site_a -ValidateOnly      # re-check an existing output
.\run_odm.ps1 -Dataset site_a -Strict            # reject anything not projected meters
```

Default ODM flags: `--orthophoto-resolution`, `--dem-resolution`, `--dsm`,
`--build-overviews`, `--max-concurrency 4`. Pass more with
`-ExtraArgs '--flag','value'`.

## Outputs (per dataset)

| Path | What |
|---|---|
| `odm_orthophoto/odm_orthophoto.tif` | **Primary deliverable**: orthorectified GeoTIFF |
| `odm_orthophoto/raster_contract.json` | Validation record: CRS, EPSG, units, cell size, geotransform, extent, width/height |
| `odm_dem/dsm.tif` | Digital surface model |
| `odm_report/report.pdf` | Processing quality report (GSD, overlap, GPS error) |

ODM automatically writes outputs in the **WGS 84 / UTM zone** for the survey
area (meters) when images have GPS EXIF.

## GeoTIFF output contract

**Required:** known CRS (projected, meters preferred) · X/Y cell size in map units ·
extent/origin · pixel-to-map geotransform · width/height in px · orthorectified.

**Rejected:** unknown spatial reference · unknown map units · missing or
meaningless cell size (e.g. identity `1 x 1` grid) · no valid geotransform.

**Warnings** (reject with `-Strict`): geographic CRS in degrees · non-meter
units · rotated (non north-up) grid · cell size outside 0.5 mm–5 m.

There is no literal "GSD" field. Ground resolution is derived as
cell size × CRS linear units.

Pixel → map (from `geotransform` `[x0, px_w, rot_x, y0, rot_y, px_h]`):

```
X = x0 + col * px_w + row * rot_x
Y = y0 + col * rot_y + row * px_h
```

For tiles: `col = tile_x_offset + local_col`, `row = tile_y_offset + local_row`
before applying the transform. Each tile must carry its source GeoTIFF ID,
X/Y offset and width/height.

## Smoke test results

| Dataset | Mode | Result | CRS | Cell size | Size |
|---|---|---|---|---|---|
| brighton_beach (18 imgs, DJI FC300S) | `-Fast` | PASS | WGS 84 / UTM 15N (EPSG:32615), m | 0.050 m | 2,120 × 1,764 px, ~106 × 88 m, RGBA |

Note: ODM orthophotos are 4-band **RGBA**. Band 4 is an alpha mask
(transparent outside the flown area), so the CV tiler should feed bands 1-3
to the detector and skip tiles that are mostly alpha = 0.

## Validator test coverage

Checked against synthetic rasters: valid UTM 17N at 0.025 m → PASS; no CRS →
REJECT; no geotransform → REJECT; plain TIFF → REJECT; WGS 84 degrees → WARN
(REJECT with `--strict`); State Plane ftUS → WARN.
