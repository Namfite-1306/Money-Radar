param([int]$Port = 8765)
$ErrorActionPreference = 'Stop'
$radarRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $radarRoot
$radarPython = Join-Path $radarRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $radarPython)) { $radarPython = 'python' }
Write-Host "Mo dashboard mo phong: http://127.0.0.1:$Port/?source=demo"
Write-Host 'Khong khoi dong bo thu SSI, khong gui Telegram. Ctrl+C de dung.'
& $radarPython app.py --port $Port
exit $LASTEXITCODE
