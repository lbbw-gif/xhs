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
    $cloudflareDir = New-Item -ItemType Directory -Force 'build\qr-receive-cloudflare'
    $cloudflareExe = Join-Path $cloudflareDir.FullName 'cloudflared.exe'
    $cloudflareLicense = Join-Path $cloudflareDir.FullName 'LICENSE-cloudflared.txt'
    if (-not (Test-Path -LiteralPath $cloudflareExe)) {
        $cloudflareDownload = Join-Path $cloudflareDir.FullName "cloudflared-$stamp.download"
        Invoke-WebRequest 'https://github.com/cloudflare/cloudflared/releases/download/2026.11.1/cloudflared-windows-amd64.exe' -OutFile $cloudflareDownload
        if ((Get-FileHash -LiteralPath $cloudflareDownload).Hash -ne '341DEDA3DB5EC498A0482254D6C38C0B7CF01A30C37BB5DD95D2216D08955E35') {
            throw 'Cloudflare 隧道组件校验失败。'
        }
        Move-Item -LiteralPath $cloudflareDownload -Destination $cloudflareExe
    }
    if (-not (Test-Path -LiteralPath $cloudflareLicense)) {
        Invoke-WebRequest 'https://raw.githubusercontent.com/cloudflare/cloudflared/2026.11.1/LICENSE' -OutFile $cloudflareLicense
    }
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
    $manifest = @{
        version=$report.version; executable=(Join-Path $releasePath '小红书助手.exe'); archive=$null;
        delivery='program_directory';
        packaged_self_test=(Join-Path $checkPath 'self-test.json')
    }
    $manifest | ConvertTo-Json | Set-Content -LiteralPath 'artifacts\latest-build.json' -Encoding UTF8
    Write-Output $manifest.executable
} finally {
    $env:PATH = $oldPath
    Pop-Location
}
