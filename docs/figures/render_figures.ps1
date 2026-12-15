# Render every ADIS figure SVG in this folder to a 1920x1080 PNG with headless Microsoft Edge.
# Usage:  powershell -File docs/figures/render_figures.ps1
$edge = @("${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
          "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
$dir = $PSScriptRoot
Get-ChildItem $dir -Filter "adis_*.svg" | ForEach-Object {
    $png = Join-Path $dir ($_.BaseName + ".png")
    $url = "file:///" + ($_.FullName -replace '\\', '/' -replace ' ', '%20')
    Start-Process -FilePath $edge -Wait -ArgumentList @("--headless=new", "--disable-gpu", "--hide-scrollbars",
        "--window-size=1920,1080", "--screenshot=`"$png`"", "`"$url`"")
    Write-Output $_.BaseName
}
