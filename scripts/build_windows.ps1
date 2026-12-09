<#
.SYNOPSIS
  Builds, tests, publishes, and packages the standalone Windows 10/11 x64 Revision Timer.

.DESCRIPTION
  Runs QuizTimer.Tests, publishes a self-contained single-file win-x64 quiz-timer.exe
  (requires .NET 10 SDK at build time; the published executable requires NO .NET or Python
  on the target Windows 10/11 x64 machine), and optionally packages an unsigned ZIP archive
  containing quiz-timer.exe, demo.ps1, and README-WINDOWS.txt.
#>
[CmdletBinding()]
param(
    [string]$Configuration = "Release",
    [string]$Runtime = "win-x64",
    [switch]$SkipTests,
    [switch]$SkipPackage
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$WinProject = Join-Path $ProjectRoot "windows\QuizTimer.Win\QuizTimer.Win.csproj"
$TestsProject = Join-Path $ProjectRoot "windows\QuizTimer.Tests\QuizTimer.Tests.csproj"
$DistRoot = Join-Path $ProjectRoot "dist"
$PublishDir = Join-Path $DistRoot $Runtime
$PackageDir = Join-Path $DistRoot "package-$Runtime"
$ZipPath = Join-Path $DistRoot "quiz-timer-$Runtime.zip"
$BinDir = Join-Path $ProjectRoot "bin"

if (-not $SkipTests) {
    Write-Host "==> [1/3] Running C# core, single-instance, and schedule tests (non-visual)"
    dotnet run --project $TestsProject -c $Configuration
    if ($LASTEXITCODE -ne 0) {
        throw "QuizTimer.Tests failed with exit code $LASTEXITCODE"
    }
}

Write-Host "==> [2/3] Publishing standalone self-contained $Runtime executable"
if (Test-Path $PublishDir) {
    Remove-Item -Recurse -Force $PublishDir
}
dotnet publish $WinProject `
    -c $Configuration `
    -r $Runtime `
    --self-contained true `
    -p:PublishSingleFile=true `
    -p:IncludeNativeLibrariesForSelfExtract=true `
    -p:EnableCompressionInSingleFile=true `
    -p:DebugType=none `
    -p:DebugSymbols=false `
    -o $PublishDir
if ($LASTEXITCODE -ne 0) {
    throw "dotnet publish failed with exit code $LASTEXITCODE"
}

$ExePath = Join-Path $PublishDir "quiz-timer.exe"
if (-not (Test-Path $ExePath)) {
    throw "Expected published executable not found at $ExePath"
}

New-Item -ItemType Directory -Force -Path $BinDir | Out-Null
Copy-Item -Force $ExePath (Join-Path $BinDir "quiz-timer.exe")
Write-Host "Published: $ExePath"
Write-Host "Copied to: $(Join-Path $BinDir 'quiz-timer.exe')"

if (-not $SkipPackage) {
    Write-Host "==> [3/3] Creating unsigned $Runtime test ZIP package"
    if (Test-Path $PackageDir) {
        Remove-Item -Recurse -Force $PackageDir
    }
    New-Item -ItemType Directory -Force -Path $PackageDir | Out-Null

    Copy-Item -Force $ExePath (Join-Path $PackageDir "quiz-timer.exe")
    Copy-Item -Force (Join-Path $PSScriptRoot "demo_windows.ps1") (Join-Path $PackageDir "demo.ps1")

    $QuickReadme = @"
Revision Timer (Quiz Timer) - Windows 10/11 x64 Public Test Build (Unsigned)
===========================================================================

Requirements:
  - Windows 10 or Windows 11 (x64)
  - No Python or .NET installation required for standalone CLI and 20-second demo.

20-Second Manual Demo (PowerShell):
  1. Extract this ZIP to a local folder (for example, C:\Tools\quiz-timer).
  2. Open PowerShell in the extracted folder.
  3. Run:
       .\quiz-timer.exe --duration 20 --title "Timed Practice Demo"
     Or run the bundled demo script:
       powershell -ExecutionPolicy Bypass -File .\demo.ps1

  Expected visual behavior on a Windows desktop:
    - A compact dark always-on-top countdown HUD appears near the top-right corner
      of the display containing your mouse cursor.
    - It does NOT steal focus from PowerShell or your editor.
    - It counts down from 00:20 to 00:00 and closes/hides automatically at expiry.
    - Click "Cancel" on the HUD (or run .\quiz-timer.exe --cancel) to stop early.

Useful Commands:
  .\quiz-timer.exe --duration 300                 # Immediate 5-minute countdown
  .\quiz-timer.exe --schedule 300 --delay 10      # Deferred start after ~10s delay
  .\quiz-timer.exe --status                       # Inspect current JSON status
  .\quiz-timer.exe --cancel                       # Cancel active or pending timer
  .\quiz-timer.exe --quit                         # Stop running timer/listener

Note on Unsigned Builds:
  This public test build is unsigned. Windows SmartScreen may show a warning on
  first launch. Download the ZIP from the repository's GitHub Releases page:
  https://github.com/I0-OVI/Revision-Timer/releases
"@
    Set-Content -Path (Join-Path $PackageDir "README-WINDOWS.txt") -Value $QuickReadme -Encoding UTF8

    $Hash = (Get-FileHash -Algorithm SHA256 (Join-Path $PackageDir "quiz-timer.exe")).Hash.ToLowerInvariant()
    Set-Content -Path (Join-Path $PackageDir "SHA256SUMS.txt") -Value "$Hash  quiz-timer.exe" -Encoding UTF8

    if (Test-Path $ZipPath) {
        Remove-Item -Force $ZipPath
    }
    Compress-Archive -Path (Join-Path $PackageDir "*") -DestinationPath $ZipPath -Force
    Write-Host "Packaged: $ZipPath"
}
