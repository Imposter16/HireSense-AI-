$ErrorActionPreference = "Stop"

if (-not $env:LOCALAPPDATA) {
    throw "LOCALAPPDATA is not available; set HIRESENSE_DATA_DIR manually."
}

$env:HIRESENSE_LOCAL_DEV = "1"
$env:HIRESENSE_STORAGE_MODE = "sqlite-dev"
$env:HIRESENSE_DATA_DIR = Join-Path $env:LOCALAPPDATA "HireSense\local-dev"

Set-Location $PSScriptRoot
uv run streamlit run app.py
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}
