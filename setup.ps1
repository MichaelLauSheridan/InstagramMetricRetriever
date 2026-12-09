# One-time setup for the SFWC Instagram metrics app (Windows PowerShell).
# Run from this folder:  powershell -ExecutionPolicy Bypass -File .\setup.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if ($PSScriptRoot.Length -gt 120) {
    Write-Warning "This folder path is long ($($PSScriptRoot.Length) chars). Windows' 260-character path limit can stop Pillow from loading. Prefer a short folder such as C:\SFWC\instagram-metrics."
}

$py = Get-Command py -ErrorAction SilentlyContinue
if ($py) { $python = "py"; $pyArgs = @("-3") } else { $python = "python"; $pyArgs = @() }
& $python @pyArgs -c "import sys; assert sys.version_info >= (3, 10), sys.version; print('Python', sys.version.split()[0])"

if (-not (Test-Path ".venv")) {
    & $python @pyArgs -m venv .venv
}
& .\.venv\Scripts\python.exe -m pip install --disable-pip-version-check --upgrade pip
& .\.venv\Scripts\python.exe -m pip install --disable-pip-version-check -r requirements.txt

New-Item -ItemType Directory -Force -Path data\sources, data\exports | Out-Null

& .\.venv\Scripts\python.exe -c "from sfwc_metrics.ocr import ocr_status; ok, msg = ocr_status(); print('OCR:', msg)"
Write-Host ""
Write-Host "Setup complete. Start the app with:  powershell -ExecutionPolicy Bypass -File .\run.ps1"
