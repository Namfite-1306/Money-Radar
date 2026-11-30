# Runs the Telegram command bot on its own (no SSI keys, no collector needed). Used by the scheduled task.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { $python = "python" }
& $python telegram_bot.py --run
exit $LASTEXITCODE
