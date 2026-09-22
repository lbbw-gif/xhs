param([string]$DataDir = "")
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonPath = Join-Path $projectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonPath)) { throw '请先按 README 建立 .venv。' }
$runArgs = @((Join-Path $projectRoot 'main.py'))
if ($DataDir) { $runArgs += @('--data-dir', $DataDir) }
& $pythonPath @runArgs
exit $LASTEXITCODE
