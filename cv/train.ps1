<#
.SYNOPSIS
    Start / pause / resume / check SegFormer training runs (Phase 4, docs/ml_plan.md).

.EXAMPLE
    .\cv\train.ps1 start  -RunId b2_cityscapes_rb3        # new run (or continue, if it exists)
    .\cv\train.ps1 pause  -RunId b2_cityscapes_rb3        # saves a checkpoint within seconds, then exits
    .\cv\train.ps1 resume -RunId b2_cityscapes_rb3        # continues from the exact step it paused at
    .\cv\train.ps1 status -RunId b2_cityscapes_rb3
    .\cv\train.ps1 resume -RunId b2_cityscapes_rb3 -BudgetHours 10   # extend the GPU-time budget

Runs detached: closing the terminal or the Claude session does not stop training.
Run from the "SAS Hackathon" folder or anywhere (paths are absolute).
#>
param(
    [Parameter(Mandatory, Position = 0)] [ValidateSet("start", "pause", "resume", "status")] [string] $Action,
    [string] $RunId = "b2_cityscapes_rb3",
    [double] $BudgetHours = 0,
    # Extra settings for a NEW run, e.g. -ExtraArgs '--rb-penalty','1.0' (ignored when resuming: config.json wins)
    [string[]] $ExtraArgs = @()
)
$Root = Split-Path -Parent $PSScriptRoot
$RunDir = Join-Path $Root "cv\runs\$RunId"
$PidFile = Join-Path $RunDir "pid.txt"
$Py = Join-Path $Root "cv\.venv\Scripts\python.exe"

function Get-RunProcess {
    if (-not (Test-Path $PidFile)) { return $null }
    $p = Get-Process -Id ([int](Get-Content $PidFile)) -ErrorAction SilentlyContinue
    if ($p -and $p.ProcessName -like "python*") { return $p } else { return $null }
}

switch ($Action) {
    { $_ -in "start", "resume" } {
        if (Get-RunProcess) { Write-Host "Run '$RunId' is already running (PID $(Get-Content $PidFile))." -ForegroundColor Yellow; exit 1 }
        New-Item -ItemType Directory -Force $RunDir | Out-Null
        Remove-Item (Join-Path $RunDir "PAUSE") -ErrorAction SilentlyContinue
        $argList = @("-u", "cv\train_segformer.py", "--run-id", $RunId, "--mode", "train")
        if ($BudgetHours -gt 0) { $argList += @("--budget-hours", $BudgetHours) }
        $argList += $ExtraArgs
        $p = Start-Process -FilePath $Py -ArgumentList $argList -WorkingDirectory $Root -WindowStyle Hidden -PassThru `
            -RedirectStandardOutput (Join-Path $RunDir "stdout.txt") -RedirectStandardError (Join-Path $RunDir "stderr.txt")
        $p.Id | Set-Content $PidFile
        Write-Host "Training '$RunId' started in the background (PID $($p.Id)). Log: $RunDir\train.log" -ForegroundColor Green
    }
    "pause" {
        if (-not (Get-RunProcess)) { Write-Host "Run '$RunId' is not running." -ForegroundColor Yellow; exit 0 }
        New-Item -ItemType File -Force (Join-Path $RunDir "PAUSE") | Out-Null
        Write-Host "Pause requested; waiting for the checkpoint..." -NoNewline
        $p = Get-RunProcess
        $p.WaitForExit(300000) | Out-Null
        Write-Host " done." -ForegroundColor Green
        Get-Content (Join-Path $RunDir "train.log") -Tail 2
    }
    "status" {
        $running = [bool](Get-RunProcess)
        Write-Host ("Run '{0}': {1}" -f $RunId, $(if ($running) { "RUNNING" } else { "not running" }))
        $s = Join-Path $RunDir "status.json"
        if (Test-Path $s) {
            $j = Get-Content $s -Raw | ConvertFrom-Json
            "  state {0} | epoch {1} | sample {2} | step {3} | GPU {4:N2} / {5} h | best val RB IoU {6} | updated {7}" -f `
                $j.state, $j.epoch, $j.sample, $j.step, $j.gpu_hours, $j.budget_hours, $j.best_rb_iou, $j.updated
        }
        $log = Join-Path $RunDir "train.log"
        if (Test-Path $log) { Get-Content $log -Tail 3 }
    }
}
