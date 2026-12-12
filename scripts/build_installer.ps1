<#
.SYNOPSIS
Build StockAnalyzer.exe and its installer (StockAnalyzer-X.Y.Z-setup.exe).

.DESCRIPTION
1. Read APP_VERSION from main.py.
2. Build the exe with PyInstaller. The build and work folders are outside
   OneDrive by default (OneDrive locks files while it syncs them).
3. Start the exe with --smoke-test against an empty working folder and check
   that it opens and closes cleanly.
4. Package the installer with Inno Setup (ISCC.exe). When Inno Setup is not
   installed this step is skipped with a message.

.EXAMPLE
.\scripts\build_installer.ps1
.\scripts\build_installer.ps1 -Python ..\venv\Scripts\python.exe -OutputDir D:\builds
#>
param(
    [string]$Python = "python",
    [string]$OutputDir = (Join-Path $env:LOCALAPPDATA "StockAnalyzerBuild"),
    [switch]$SkipInstaller
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$match = Select-String -Path "main.py" -Pattern '^APP_VERSION = "([^"]+)"'
if ($null -eq $match) { throw "APP_VERSION not found in main.py" }
$version = $match.Matches[0].Groups[1].Value
Write-Host "Stock Analyzer $version"

$dist = Join-Path $OutputDir "dist"
$work = Join-Path $OutputDir "build"
$appDir = Join-Path $dist "StockAnalyzer"
$exe = Join-Path $appDir "StockAnalyzer.exe"

if (Get-Process StockAnalyzer -ErrorAction SilentlyContinue) {
    throw "StockAnalyzer.exe is running; close it before building."
}
if (Test-Path $appDir) { Remove-Item $appDir -Recurse -Force }

Write-Host "== PyInstaller -> $appDir"
& $Python -m PyInstaller StockAnalyzer.spec --noconfirm --distpath $dist --workpath $work
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed ($LASTEXITCODE)" }

Write-Host "== Smoke test"
$smokeDir = Join-Path ([IO.Path]::GetTempPath()) "StockAnalyzerSmoke-$PID"
New-Item -ItemType Directory -Force $smokeDir | Out-Null
$env:STOCK_ANALYZER_DATA_DIR = $smokeDir
try {
    $process = Start-Process -FilePath $exe -ArgumentList "--smoke-test" -PassThru
    if (-not $process.WaitForExit(120000)) {
        $process.Kill()
        throw "Smoke test did not finish in 2 minutes"
    }
    if ($process.ExitCode -ne 0) { throw "Smoke test exited with $($process.ExitCode)" }
} finally {
    Remove-Item Env:\STOCK_ANALYZER_DATA_DIR
    Remove-Item $smokeDir -Recurse -Force -ErrorAction SilentlyContinue
}
Write-Host "Smoke test passed"

if ($SkipInstaller) { Write-Host "Installer skipped (-SkipInstaller)"; exit 0 }

$iscc = Get-Command ISCC.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source
if (-not $iscc) {
    $iscc = @(
        "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
        "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
        "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
    ) | Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $iscc) {
    Write-Warning ("Inno Setup is not installed, so no installer was made. " +
        "Install it (winget install JRSoftware.InnoSetup) and run this again. " +
        "The exe is ready in $appDir")
    exit 0
}

Write-Host "== Inno Setup -> $OutputDir"
& $iscc "/DAppVersion=$version" "/DSourceDir=$appDir" "/DOutputDir=$OutputDir" "installer\StockAnalyzer.iss"
if ($LASTEXITCODE -ne 0) { throw "ISCC failed ($LASTEXITCODE)" }
$setup = Join-Path $OutputDir "StockAnalyzer-$version-setup.exe"
Write-Host "Installer: $setup"
