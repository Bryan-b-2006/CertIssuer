# start_app.ps1: run CertIssuer locally on Windows (PowerShell).
#   .\start_app.ps1        install deps, migrate, start dev server (+ inline job worker)
$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

$venv = @(".venv", "venv") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $venv) {
    Write-Host "Creating virtual environment in .venv"
    python -m venv .venv
    $venv = ".venv"
}
$python = Join-Path $venv "Scripts\python.exe"

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "Created .env from .env.example: review it."
}

& $python -m pip install --quiet -r requirements.txt
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $python -m flask --app wsgi db upgrade
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $python run.py
