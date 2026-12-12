# Builds dist\installer\CompanionForVLC-Setup.exe
#
# Prerequisites (CI does all of this for you):
#   * Python 3.10+ on PATH
#   * Inno Setup 6   https://jrsoftware.org/isdl.php
#   * a "vendor" folder containing ffmpeg.exe and ffprobe.exe
#     (plus any .dll files that came with them, if you use a "shared" build)
#
# Usage:  .\build.ps1 [-Version 1.0.0]
param([string]$Version = "0.0.0")

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path "vendor\ffmpeg.exe") -or -not (Test-Path "vendor\ffprobe.exe")) {
    throw "Put ffmpeg.exe and ffprobe.exe (and their DLLs, if any) into the 'vendor' folder first."
}

python -m pip install --upgrade pip
python -m pip install -r requirements.txt

foreach ($d in "build", "dist") {
    if (Test-Path $d) { Remove-Item $d -Recurse -Force }
}

python -m PyInstaller --noconfirm --clean --windowed --name CompanionForVLC `
    --icon assets\icon.ico --add-data "assets\icon.ico;assets" `
    src\companion_for_vlc.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

$iscc = $null
$cmd = Get-Command iscc.exe -ErrorAction SilentlyContinue
if ($cmd) { $iscc = $cmd.Source }
if (-not $iscc) {
    foreach ($p in @(
        "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
        "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
        "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe")) {
        if (Test-Path $p) { $iscc = $p; break }
    }
}
if (-not $iscc) { throw "Inno Setup 6 not found. Install it from https://jrsoftware.org/isdl.php" }

& $iscc "/DAppVersion=$Version" installer\setup.iss
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }

Write-Host ""
Write-Host "Built: dist\installer\CompanionForVLC-Setup.exe"
