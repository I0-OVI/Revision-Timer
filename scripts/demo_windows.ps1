<#
.SYNOPSIS
  Runs a 20-second manual visual demo of the standalone Windows floating countdown HUD.

.DESCRIPTION
  Works with zero Python and zero .NET installed when placed next to quiz-timer.exe
  (or inside the repo with bin\quiz-timer.exe / dist\win-x64\quiz-timer.exe built).
#>
[CmdletBinding()]
param(
    [int]$Duration = 20,
    [string]$Title = "Timed Practice Demo"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$Candidates = @(
    (Join-Path $PSScriptRoot "quiz-timer.exe"),
    (Join-Path (Split-Path -Parent $PSScriptRoot) "bin\quiz-timer.exe"),
    (Join-Path (Split-Path -Parent $PSScriptRoot) "dist\win-x64\quiz-timer.exe")
)

$ExePath = $Candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $ExePath) {
    Write-Error "quiz-timer.exe not found. Download and extract quiz-timer-win-x64.zip from https://github.com/I0-OVI/Revision-Timer/releases or build locally with scripts\build_windows.ps1."
    exit 1
}

$Output = & $ExePath --duration $Duration --title $Title
$Code = $LASTEXITCODE
Write-Output $Output
if ($Code -ne 0) {
    Write-Error "Failed to start timer (exit code $Code). Check the JSON output above for details."
    exit $Code
}

Write-Host "Started ${Duration}-second native Windows floating timer near top-right (always-on-top, no focus steal; auto-closes at 00:00, or click Cancel / run '.\quiz-timer.exe --cancel')."
