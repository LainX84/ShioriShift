# Crea l'eseguibile Windows / Builds the Windows executable -> dist\ShioriShift\
param([switch]$Clean)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$py = if (Test-Path ".\venv\Scripts\python.exe") { ".\venv\Scripts\python.exe" } else { "python" }
& $py -m pip install --quiet pyinstaller
if ($Clean) { Remove-Item build, dist -Recurse -Force -ErrorAction SilentlyContinue }
& $py -m PyInstaller --noconfirm ShioriShift.spec
Write-Host "OK: dist\ShioriShift\ShioriShift.exe"
