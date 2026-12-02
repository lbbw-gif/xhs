param([string]$DataDirectory)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
$pythonPath = Join-Path $projectRoot '.venv\Scripts\python.exe'
$stagingRoot = Join-Path $projectRoot ('build\release-' + $stamp)
$oldPath = $env:PATH
$latestBuild = Join-Path $projectRoot 'artifacts\latest-build.json'
$bindLocalData = $PSBoundParameters.ContainsKey('DataDirectory')

if (-not $bindLocalData -and (Test-Path -LiteralPath $latestBuild -PathType Leaf)) {
    $previous = Get-Content -LiteralPath $latestBuild -Raw -Encoding UTF8 | ConvertFrom-Json
    $previousDirectory = Split-Path -Parent $previous.executable
    if (-not $previousDirectory -or -not (Test-Path -LiteralPath $previousDirectory -PathType Container)) {
        throw "上次交付的程序目录不可用：$previousDirectory。请用 -DataDirectory 指定原资料目录。"
    }
    $previousSettings = Join-Path $previousDirectory 'settings.json'
    if (Test-Path -LiteralPath $previousSettings -PathType Leaf) {
        $DataDirectory = (Get-Content -LiteralPath $previousSettings -Raw -Encoding UTF8 | ConvertFrom-Json).data_dir
        $bindLocalData = $true
    } elseif ($previous.local_data_bound -eq $true) {
        throw "上次交付缺少资料目录设置：$previousSettings。请用 -DataDirectory 指定原资料目录。"
    } else {
        $previousDefault = Join-Path $previousDirectory 'artifacts\gui-development\data'
        if (Test-Path -LiteralPath (Join-Path $previousDefault 'xhs.sqlite3') -PathType Leaf) {
            $DataDirectory = $previousDefault
            $bindLocalData = $true
        }
    }
}
if ($bindLocalData) {
    if ($DataDirectory -notmatch '^[A-Za-z]:[\\/]') {
        throw '资料目录必须是本机磁盘上的绝对路径。'
    }
    $DataDirectory = (Resolve-Path -LiteralPath $DataDirectory).Path
    if (-not (Test-Path -LiteralPath (Join-Path $DataDirectory 'xhs.sqlite3') -PathType Leaf) -or
        (Test-Path -LiteralPath (Join-Path $DataDirectory 'RESTORE_FAILED.txt'))) {
        throw "无法沿用此资料目录：$DataDirectory"
    }
}

Push-Location $projectRoot
try {
    & $pythonPath -m pytest -p no:cacheprovider
    if ($LASTEXITCODE -ne 0) { throw '测试失败，停止打包。' }
    try {
        # Avoid collecting unrelated native libraries such as Poppler ICU from host PATH.
        $env:PATH = "$env:SystemRoot\System32;$env:SystemRoot;" + (Split-Path $pythonPath)
        & $pythonPath -m PyInstaller --noconfirm --clean '小红书助手.spec' --distpath $stagingRoot --workpath ('build\work-' + $stamp)
        if ($LASTEXITCODE -ne 0) { throw '打包失败。' }
    } finally { $env:PATH = $oldPath }
    $stageDirectory = Join-Path $stagingRoot '小红书助手'
    $stageExe = Join-Path $stageDirectory '小红书助手.exe'
    $checkPath = Join-Path $projectRoot ('artifacts\packaged-' + $stamp)
    $process = Start-Process -FilePath $stageExe -ArgumentList @('--self-test', ('"' + $checkPath + '"')) -WindowStyle Hidden -PassThru
    if (-not $process.WaitForExit(60000)) {
        $process.Kill()
        throw '打包自检超过60秒，已停止本次自检进程。'
    }
    if ($process.ExitCode -ne 0) { throw '打包自检失败。' }
    $report = Get-Content -LiteralPath (Join-Path $checkPath 'self-test.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    if (-not $report.passed) { throw '打包自检报告未通过。' }
    if ($bindLocalData) {
        $compatibilityCheck = @'
import sqlite3, sys
from pathlib import Path
from contextlib import closing
with closing(sqlite3.connect(Path(sys.argv[1]).as_uri() + '?mode=ro', uri=True)) as db:
    identity = db.execute('PRAGMA application_id').fetchone()[0]
    version = db.execute('PRAGMA user_version').fetchone()[0]
    if identity != 0x58485341 or not 0 < version <= int(sys.argv[2]):
        sys.exit(f'Incompatible database (application_id={identity}, schema={version}, executable schema={sys.argv[2]})')
'@
        & $pythonPath -c $compatibilityCheck (Join-Path $DataDirectory 'xhs.sqlite3') $report.health.schema_version
        if ($LASTEXITCODE -ne 0) { throw '正式 EXE 与本地资料库不兼容，已停止交付。' }
    }
    $releaseName = '小红书助手-3A-' + $stamp
    $releasePath = Join-Path $projectRoot ('dist\' + $releaseName)
    New-Item -ItemType Directory -Path $releasePath -ErrorAction Stop | Out-Null
    Get-ChildItem -LiteralPath $stageDirectory | Copy-Item -Destination $releasePath -Recurse
    if ($bindLocalData) {
        $releaseSettings = Join-Path $releasePath 'settings.json'
        @{data_dir=$DataDirectory} | ConvertTo-Json | Set-Content -LiteralPath $releaseSettings -Encoding UTF8
        $savedData = (Get-Content -LiteralPath $releaseSettings -Raw -Encoding UTF8 | ConvertFrom-Json).data_dir
        if ($savedData -cne $DataDirectory) { throw '打包后的资料目录设置验证失败。' }
    }
    $manifest = @{
        version=$report.version; executable=(Join-Path $releasePath '小红书助手.exe'); archive=$null;
        delivery='program_directory';
        packaged_self_test=(Join-Path $checkPath 'self-test.json')
        local_data_bound=$bindLocalData
    }
    $manifest | ConvertTo-Json | Set-Content -LiteralPath $latestBuild -Encoding UTF8
    Write-Output $manifest.executable
} finally {
    $env:PATH = $oldPath
    Pop-Location
}
