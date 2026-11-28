# Runs the health check; sends a Telegram alert (rate limited) when the collector needs attention.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { $python = "python" }
& $python health.py --notify
exit $LASTEXITCODE
