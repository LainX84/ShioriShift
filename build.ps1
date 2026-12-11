# Crea l'eseguibile Windows / Builds the Windows executable -> dist\ShioriShift\
#   .\build.ps1             cartella portabile / portable folder
#   .\build.ps1 -Installer  anche il setup / also the installer (Inno Setup 6) -> ShioriShift-v<versione>-windows-x64-setup.exe
param([switch]$Clean, [switch]$Installer)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$py = if (Test-Path ".\venv\Scripts\python.exe") { ".\venv\Scripts\python.exe" } else { "python" }
& $py -m pip install --quiet pyinstaller
if ($Clean) { Remove-Item build, dist -Recurse -Force -ErrorAction SilentlyContinue }
& $py -m PyInstaller --noconfirm ShioriShift.spec
Write-Host "OK: dist\ShioriShift\ShioriShift.exe"
if ($Installer) {
    $iscc = Get-Command iscc.exe -ErrorAction SilentlyContinue
    $iscc = if ($iscc) { $iscc.Source } else { "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" }
    if (-not (Test-Path $iscc)) { throw "Inno Setup 6 non trovato: installalo da https://jrsoftware.org/isdl.php (o: winget install JRSoftware.InnoSetup)" }
    $version = (Select-String -Path app\__init__.py -Pattern '__version__\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value
    & $iscc /Qp "/DAppVersion=$version" "/DTag=v$version" installer\ShioriShift.iss
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup: errore $LASTEXITCODE" }
    Write-Host "OK: ShioriShift-v$version-windows-x64-setup.exe"
}
