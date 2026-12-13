# FancySS Controller — Windows 本地打包脚本（PRD 4.1 Phase 3 任务 5）
#
# 用法：
#   scripts/build.ps1                      # 默认 onefile + 冒烟 + zip
#   scripts/build.ps1 -Mode onedir         # onedir 布局（启动更快，无自解压）
#   scripts/build.ps1 -Version 1.0.0       # 指定版本号（写入 exe 版本资源）
#   scripts/build.ps1 -SkipSmoke           # 跳过打包后冒烟（快速重打）
#
# 产物：
#   dist/FancySS-Controller.exe（onedir: dist/FancySS-Controller/）
#   dist/release/FancySS-Controller-<ver>-<platform>/    发布目录
#   dist/release/FancySS-Controller-<ver>-<platform>.zip 发布压缩包
#
# 平台标识自动识别：win-x64 / win-arm64（随本机 Python 架构）。
# 冒烟：offscreen 平台启动打包产物，轮询日志「主窗口已显示」后终止
#（同时验证 bootloader、PySide6 插件收集与 config/logs 的 exe 旁生成逻辑）。

[CmdletBinding()]
param(
    [ValidateSet('onefile', 'onedir')]
    [string]$Mode = 'onefile',
    [string]$Version = '0.0.0-dev',
    [switch]$SkipSmoke
)

$ErrorActionPreference = 'Stop'

# --- 定位项目根与 Python -------------------------------------------------
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Root = Split-Path -Parent $ScriptDir
Set-Location $Root

$Py = Join-Path $Root '.venv\Scripts\python.exe'
if (-not (Test-Path $Py)) {
    $Py = (Get-Command python -ErrorAction SilentlyContinue).Source
    if (-not $Py) { throw '未找到 .venv，且系统 PATH 中无 python。请先创建虚拟环境。' }
}
Write-Host "== Python: $Py" -ForegroundColor Cyan

# --- 依赖（幂等，秒级完成） ------------------------------------------------
Write-Host "== 安装构建依赖（requirements-build.txt）" -ForegroundColor Cyan
& $Py -m pip install -q -r requirements-build.txt
if ($LASTEXITCODE -ne 0) { throw "pip install 失败（exit $LASTEXITCODE）" }

# --- 平台标识（以 Python 解释器架构为准 = 打包产物架构，而非 PowerShell 进程）---
$pyMachine = (& $Py -c "import platform; print(platform.machine())").Trim()
$PlatformId = if ($pyMachine -eq 'ARM64') { 'win-arm64' } else { 'win-x64' }
Write-Host "== 平台标识: $PlatformId（Python 架构 $pyMachine）" -ForegroundColor Cyan

# --- 清理旧产物 -------------------------------------------------------------
if (Test-Path .\build)   { Remove-Item .\build -Recurse -Force }
if (Test-Path .\dist)    { Remove-Item .\dist -Recurse -Force }

# --- 打包 -------------------------------------------------------------------
Write-Host "== PyInstaller 打包（mode=$Mode version=$Version）" -ForegroundColor Cyan
$env:FANCYSS_MODE = $Mode
$env:FANCYSS_VERSION = $Version
try {
    & $Py -m PyInstaller packaging/FancySS-Controller.spec --noconfirm --clean
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller 失败（exit $LASTEXITCODE）" }
} finally {
    Remove-Item Env:FANCYSS_MODE -ErrorAction SilentlyContinue
    Remove-Item Env:FANCYSS_VERSION -ErrorAction SilentlyContinue
}

$distExe = if ($Mode -eq 'onefile') {
    Join-Path $Root 'dist\FancySS-Controller.exe'
} else {
    Join-Path $Root 'dist\FancySS-Controller\FancySS-Controller.exe'
}
if (-not (Test-Path $distExe)) { throw "打包产物缺失：$distExe" }

# --- 冒烟：offscreen 启动，验证完整启动链 ------------------------------------
if (-not $SkipSmoke) {
    Write-Host "== 冒烟测试（offscreen，验证启动链与路径分离逻辑）" -ForegroundColor Cyan
    $smokeDir = Join-Path $Root ".temp\smoke-$PlatformId"
    if (Test-Path $smokeDir) { Remove-Item $smokeDir -Recurse -Force }
    New-Item -ItemType Directory -Path $smokeDir | Out-Null
    if ($Mode -eq 'onefile') {
        Copy-Item $distExe (Join-Path $smokeDir 'FancySS-Controller.exe')
    } else {
        Copy-Item (Join-Path $Root 'dist\FancySS-Controller') $smokeDir -Recurse   # → $smokeDir\FancySS-Controller\
    }
    $smokeExe = if ($Mode -eq 'onefile') {
        Join-Path $smokeDir 'FancySS-Controller.exe'
    } else {
        Join-Path $smokeDir 'FancySS-Controller\FancySS-Controller.exe'
    }
    # config/logs 生成在可执行文件旁（paths.py 的 exe 分离逻辑）
    $logFile = Join-Path (Split-Path -Parent $smokeExe) 'logs\fancyss-controller.log'

    $prevQpa = $env:QT_QPA_PLATFORM
    $env:QT_QPA_PLATFORM = 'offscreen'
    # 冒烟为无人值守场景：跳过 main.py 的管理员提权重启（UAC 会阻断脚本）
    $env:FANCYSS_NO_ELEVATE = '1'
    $proc = $null
    try {
        $proc = Start-Process -FilePath $smokeExe -PassThru
        $deadline = [DateTime]::UtcNow.AddSeconds(120)   # onefile 首启需自解压，放宽
        $ok = $false
        while ([DateTime]::UtcNow -lt $deadline) {
            if ($proc.HasExited) {
                throw "冒烟失败：进程提前退出（exit code $($proc.ExitCode)）"
            }
            if ((Test-Path $logFile) -and
                (Select-String -LiteralPath $logFile -Pattern '主窗口已显示' -Quiet)) {
                $ok = $true
                break
            }
            Start-Sleep -Seconds 2
        }
        if (-not $ok) { throw '冒烟失败：120 秒内未见「主窗口已显示」日志' }
        Write-Host "   启动链 OK（日志：主窗口已显示）" -ForegroundColor Green
    } finally {
        if ($proc -and -not $proc.HasExited) {
            Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
            # onefile 强杀会在 %TEMP% 残留 _MEIxxxxxx，属已知 PyInstaller 行为，
            # 本机短命环境不处理；介意可手动清理 %TEMP%\_MEI*
        }
        if ($null -ne $prevQpa) { $env:QT_QPA_PLATFORM = $prevQpa }
        else { Remove-Item Env:QT_QPA_PLATFORM -ErrorAction SilentlyContinue }
        Remove-Item Env:FANCYSS_NO_ELEVATE -ErrorAction SilentlyContinue
        # 强杀后句柄释放有延迟，重试清理冒烟目录（失败仅提示，不阻断构建）
        for ($i = 0; $i -lt 3 -and (Test-Path $smokeDir); $i++) {
            Start-Sleep -Milliseconds 800
            Remove-Item $smokeDir -Recurse -Force -ErrorAction SilentlyContinue
        }
        if (Test-Path $smokeDir) {
            Write-Host "   提示：冒烟目录 $smokeDir 被占用未自动清理，可手动删除" -ForegroundColor Yellow
        }
    }
}

# --- 组装发布目录（PRD 4.4：exe + config.yaml + README.md） ------------------
$releaseName = "FancySS-Controller-$Version-$PlatformId"
$stage = Join-Path $Root "dist\release\$releaseName"
New-Item -ItemType Directory -Path $stage -Force | Out-Null

if ($Mode -eq 'onefile') {
    Copy-Item $distExe $stage
} else {
    # onedir：平铺复制内容（exe + _internal/）到发布根，与 onefile 结构保持同级
    Copy-Item (Join-Path $Root 'dist\FancySS-Controller\*') $stage -Recurse
}
Copy-Item (Join-Path $Root 'packaging\RELEASE-README.md') (Join-Path $stage 'README.md')

# 生成默认 config.yaml 模板（与应用首启自动创建的内容完全一致）
& $Py -c "from pathlib import Path; from app.config import create_default_config; create_default_config(Path(r'$stage') / 'config.yaml')"
if ($LASTEXITCODE -ne 0) { throw 'config.yaml 模板生成失败' }

$zipPath = Join-Path $Root "dist\release\$releaseName.zip"
if (Test-Path $zipPath) { Remove-Item $zipPath -Force }
Compress-Archive -Path $stage -DestinationPath $zipPath

Write-Host ""
Write-Host "== 完成" -ForegroundColor Green
Write-Host "   发布目录: $stage"
$sizeMb = [Math]::Round((Get-Item $zipPath).Length / 1MB, 1)
Write-Host "   发布压缩包: $zipPath ($sizeMb MB)"
