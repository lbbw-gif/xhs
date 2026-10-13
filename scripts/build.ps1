$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
$pythonPath = Join-Path $projectRoot '.venv\Scripts\python.exe'
$stagingRoot = Join-Path $projectRoot ('build\release-' + $stamp)
$oldPath = $env:PATH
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
    $releaseName = '小红书助手-3A-' + $stamp
    $releasePath = Join-Path $projectRoot ('dist\' + $releaseName)
    New-Item -ItemType Directory -Path $releasePath -ErrorAction Stop | Out-Null
    Get-ChildItem -LiteralPath $stageDirectory | Copy-Item -Destination $releasePath -Recurse
    $zipPath = $releasePath + '.zip'
    Compress-Archive -LiteralPath $releasePath -DestinationPath $zipPath
    $manifest = @{
        version=$report.version; executable=(Join-Path $releasePath '小红书助手.exe'); archive=$zipPath;
        archive_sha256=(Get-FileHash -LiteralPath $zipPath -Algorithm SHA256).Hash;
        packaged_self_test=(Join-Path $checkPath 'self-test.json')
    }
    $manifest | ConvertTo-Json | Set-Content -LiteralPath 'artifacts\latest-build.json' -Encoding UTF8
    Write-Output $manifest.executable
    Write-Output $zipPath
} finally {
    $env:PATH = $oldPath
    Pop-Location
}
