param([switch]$DryRun)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonw = Join-Path $projectRoot '.venv\Scripts\pythonw.exe'
$mainPy = Join-Path $projectRoot 'main.py'

if (-not (Test-Path -LiteralPath $pythonw -PathType Leaf)) {
    $msg = "未找到虚拟环境 Python：$pythonw"
    if ($DryRun) { Write-Error $msg; exit 1 }
    [void](New-Object -ComObject WScript.Shell).Popup($msg, 0, '小红书助手（源码直跑版）', 48)
    exit 1
}

$dataDir = $null
$latestBuild = Join-Path $projectRoot 'artifacts\latest-build.json'
if (Test-Path -LiteralPath $latestBuild -PathType Leaf) {
    try {
        $manifest = Get-Content -LiteralPath $latestBuild -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($manifest.executable) {
            $buildSettings = Join-Path (Split-Path -Parent $manifest.executable) 'settings.json'
            if (Test-Path -LiteralPath $buildSettings -PathType Leaf) {
                $candidate = (Get-Content -LiteralPath $buildSettings -Raw -Encoding UTF8 | ConvertFrom-Json).data_dir
                if ($candidate -and (Test-Path -LiteralPath (Join-Path $candidate 'xhs.sqlite3') -PathType Leaf)) {
                    $dataDir = $candidate
                }
            }
        }
    } catch {
        $dataDir = $null
    }
}

if (-not $dataDir) {
    $devSettings = Join-Path $projectRoot 'artifacts\gui-development\settings.json'
    if (Test-Path -LiteralPath $devSettings -PathType Leaf) {
        try {
            $candidate = (Get-Content -LiteralPath $devSettings -Raw -Encoding UTF8 | ConvertFrom-Json).data_dir
            if ($candidate -and (Test-Path -LiteralPath (Join-Path $candidate 'xhs.sqlite3') -PathType Leaf)) {
                $dataDir = $candidate
            }
        } catch {
            $dataDir = $null
        }
    }
}

if (-not $dataDir) {
    $devData = Join-Path $projectRoot 'artifacts\gui-development\data'
    if (Test-Path -LiteralPath $devData -PathType Container) {
        $dataDir = $devData
    }
}

if (-not $dataDir) { $dataDir = Join-Path $projectRoot 'artifacts\gui-development\data' }

if ($DryRun) {
    $remembered = Join-Path $projectRoot 'artifacts\gui-development\source-launcher.json'
    if (Test-Path -LiteralPath $remembered -PathType Leaf) {
        $dataDir = (Get-Content -LiteralPath $remembered -Raw -Encoding UTF8 | ConvertFrom-Json).data_dir
    }
    Write-Output "PYTHONW=$pythonw"
    Write-Output "MAIN=$mainPy"
    Write-Output "DATA_DIR=$dataDir"
    exit 0
}

$env:XHS_ENABLE_SOURCE_BRIDGE = '1'
$argsList = @("`"$mainPy`"", '--initial-data-dir', "`"$dataDir`"")
Start-Process -FilePath $pythonw -ArgumentList $argsList -WorkingDirectory $projectRoot
