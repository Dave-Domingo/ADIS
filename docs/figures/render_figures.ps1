# Render every ADIS figure SVG in this folder to a PNG with headless Microsoft Edge.
# Each PNG uses its SVG's own width and height (most are 1920x1080, adis_full_flow is 1920x8460).
# Usage:  powershell -File docs/figures/render_figures.ps1
$edge = @("${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
          "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
$dir = $PSScriptRoot
Get-ChildItem $dir -Filter "adis_*.svg" | ForEach-Object {
    $head = Get-Content $_.FullName -TotalCount 1
    $w = 1920; $h = 1080
    if ($head -match 'width="(\d+)"') { $w = [int]$Matches[1] }
    if ($head -match 'height="(\d+)"') { $h = [int]$Matches[1] }
    $png = Join-Path $dir ($_.BaseName + ".png")
    $url = "file:///" + ($_.FullName -replace '\\', '/' -replace ' ', '%20')
    Start-Process -FilePath $edge -Wait -ArgumentList @("--headless=new", "--disable-gpu", "--hide-scrollbars",
        "--window-size=$w,$h", "--screenshot=`"$png`"", "`"$url`"")
    Write-Output "$($_.BaseName) ($w x $h)"
}
