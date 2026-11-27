param([switch]$DryRun)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$latestBuild = Join-Path $projectRoot 'artifacts\latest-build.json'
$exe = $null

if (Test-Path -LiteralPath $latestBuild -PathType Leaf) {
    try {
        $manifest = Get-Content -LiteralPath $latestBuild -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($manifest.executable -and (Test-Path -LiteralPath $manifest.executable -PathType Leaf)) {
            $exe = $manifest.executable
        }
    } catch {
        $exe = $null
    }
}

if (-not $exe) {
    $distRoot = Join-Path $projectRoot 'dist'
    if (Test-Path -LiteralPath $distRoot -PathType Container) {
        $candidates = Get-ChildItem -LiteralPath $distRoot -Directory -ErrorAction SilentlyContinue |
            ForEach-Object {
                $candidate = Join-Path $_.FullName '小红书助手.exe'
                if (Test-Path -LiteralPath $candidate -PathType Leaf) {
                    Get-Item -LiteralPath $candidate
                }
            } |
            Sort-Object LastWriteTime -Descending
        if ($candidates) {
            $exe = $candidates[0].FullName
        }
    }
}

if (-not $exe) {
    if ($DryRun) {
        Write-Error '未找到已打包的小红书助手程序，请先运行打包脚本。'
        exit 1
    }
    $shell = New-Object -ComObject WScript.Shell
    [void]$shell.Popup('未找到已打包的小红书助手程序，请先运行打包脚本。', 0, '小红书助手启动器', 48)
    exit 1
}

if ($DryRun) {
    Write-Output $exe
    exit 0
}

Start-Process -FilePath $exe -WorkingDirectory (Split-Path -Parent $exe)
