<#
.SYNOPSIS
    Builds a standalone Windows executable for aokihub using PyInstaller.

.DESCRIPTION
    Produces dist\aokihub.exe (one file, no console window) with the sample
    pack.json and items.dat bundled in. Requires Python 3.10+ and PyInstaller.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
#>

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

Write-Host '[aokihub] checking PyInstaller...' -ForegroundColor Cyan
python -c "import PyInstaller" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host '[aokihub] installing PyInstaller...' -ForegroundColor Yellow
    python -m pip install --disable-pip-version-check pyinstaller
}

Write-Host '[aokihub] building aokihub.exe ...' -ForegroundColor Cyan
python -m PyInstaller --noconfirm --clean --onefile --windowed `
    --name aokihub `
    --add-data "pack.json;." `
    --add-data "items.dat;." `
    --add-data "assets;assets" `
    --collect-all lupa `
    app.py

Write-Host ''
if (Test-Path -LiteralPath '.\dist\aokihub.exe') {
    $sz = [Math]::Round((Get-Item '.\dist\aokihub.exe').Length / 1MB, 2)
    Write-Host ("[ ok ] Built .\dist\aokihub.exe ({0} MB)" -f $sz) -ForegroundColor Green
} else {
    Write-Host '[fail] Build did not produce dist\aokihub.exe' -ForegroundColor Red
    exit 1
}
