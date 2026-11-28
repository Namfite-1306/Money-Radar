# Starts the SSI collector with the project's virtualenv. Used by the scheduled task.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { $python = "python" }
& $python collect_ssi.py
exit $LASTEXITCODE
