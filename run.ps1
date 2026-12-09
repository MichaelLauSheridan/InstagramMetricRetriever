# Start the app on this computer only (http://localhost:8501).
# Run from this folder:  powershell -ExecutionPolicy Bypass -File .\run.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Error "Run setup.ps1 first."
}
# Usage statistics are disabled in .streamlit\config.toml; repeated here so it holds even if that file is edited.
$env:STREAMLIT_BROWSER_GATHER_USAGE_STATS = "false"
Start-Process "http://localhost:8501"
& .\.venv\Scripts\python.exe -m streamlit run app.py --server.address 127.0.0.1 --server.port 8501
