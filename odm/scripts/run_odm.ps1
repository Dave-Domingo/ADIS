<#
.SYNOPSIS
    Run OpenDroneMap on a dataset, then validate the orthophoto against the GeoTIFF contract.

.EXAMPLE
    .\run_odm.ps1 -Dataset smoke_test
    .\run_odm.ps1 -Dataset smoke_test -Fast
    .\run_odm.ps1 -Dataset site_a -ResolutionCm 2.5 -ExtraArgs '--rerun-from','odm_orthophoto'
    .\run_odm.ps1 -Dataset site_a -ValidateOnly
#>
param(
    # Folder name under odm\datasets\ containing an images\ subfolder.
    [Parameter(Mandatory)] [string] $Dataset,
    # Target orthophoto/DEM resolution in cm/pixel (ODM caps this at its GSD estimate).
    [double] $ResolutionCm = 5,
    # Orthophoto-only pipeline from the sparse reconstruction: much faster, lower quality.
    [switch] $Fast,
    # Max parallel processes; peak memory is ~1 GB per thread.
    [int] $MaxConcurrency = 4,
    # Skip ODM and only re-validate an existing orthophoto.
    [switch] $ValidateOnly,
    # Reject (not just warn) if the orthophoto isn't projected in meters.
    [switch] $Strict,
    # Any additional ODM flags, passed through verbatim.
    [string[]] $ExtraArgs = @(),
    [string] $Image = "opendronemap/odm:latest"
)

# Not "Stop": ODM logs to stderr, and Windows PowerShell 5.1 turns redirected native
# stderr into terminating errors. Failures are caught via $LASTEXITCODE / throw instead.
$ErrorActionPreference = "Continue"
$OdmRoot     = Split-Path -Parent $PSScriptRoot
$DatasetsDir = Join-Path $OdmRoot "datasets"
$ScriptsDir  = $PSScriptRoot
$DatasetDir  = Join-Path $DatasetsDir $Dataset
$ImagesDir   = Join-Path $DatasetDir "images"

if (-not $ValidateOnly) {
    if (-not (Test-Path $ImagesDir)) {
        throw "No images folder at $ImagesDir. Put drone photos in datasets\$Dataset\images\."
    }
    $count = (Get-ChildItem $ImagesDir -File | Where-Object { $_.Extension -match '^\.(jpe?g|tiff?|png|dng)$' }).Count
    if ($count -lt 5) { throw "Found $count images in $ImagesDir; ODM needs at least 5 overlapping images." }
    Write-Host "Processing $count images in '$Dataset'..." -ForegroundColor Cyan

    $odmArgs = @(
        "--project-path", "/datasets", $Dataset,
        "--orthophoto-resolution", $ResolutionCm,
        "--dem-resolution", $ResolutionCm,
        "--dsm",
        "--build-overviews",
        "--max-concurrency", $MaxConcurrency
    )
    if ($Fast) { $odmArgs += "--fast-orthophoto" }
    $odmArgs += $ExtraArgs

    $started = Get-Date
    docker run --rm -v "${DatasetsDir}:/datasets" $Image @odmArgs
    if ($LASTEXITCODE -ne 0) { throw "ODM failed with exit code $LASTEXITCODE" }
    Write-Host ("ODM finished in {0:hh\:mm\:ss}" -f ((Get-Date) - $started)) -ForegroundColor Green
}

$OrthoDir = Join-Path $DatasetDir "odm_orthophoto"
if (-not (Test-Path (Join-Path $OrthoDir "odm_orthophoto.tif"))) {
    throw "No orthophoto at $OrthoDir\odm_orthophoto.tif"
}

Write-Host "`nValidating orthophoto against GeoTIFF contract..." -ForegroundColor Cyan
docker run --rm --entrypoint python3 `
    -v "${ScriptsDir}:/scripts:ro" -v "${OrthoDir}:/data" `
    $Image /scripts/validate_geotiff.py /data/odm_orthophoto.tif --json-out /data/raster_contract.json @(if ($Strict) { "--strict" })
$status = $LASTEXITCODE
if ($status -eq 0) { Write-Host "PASS - ready for tiling (cv/tile_orthophoto.py)." -ForegroundColor Green }
else { Write-Host "REJECT - see errors above." -ForegroundColor Red }
exit $status
