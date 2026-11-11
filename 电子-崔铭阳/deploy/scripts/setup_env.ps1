<#
.SYNOPSIS
    一键准备 Python 开发环境：检查版本 → 建虚拟环境 → 升级 pip → 装依赖 → 自检。

.DESCRIPTION
    适用于 Windows PowerShell 5.1 及以上。默认在项目根目录创建 .venv，
    依赖文件默认为 requirements.txt（本项目运行时无第三方依赖，文件内只有注释，脚本会自动跳过安装）。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\deploy\scripts\setup_env.ps1

.EXAMPLE
    # 没网或只想快速检查
    powershell -ExecutionPolicy Bypass -File .\deploy\scripts\setup_env.ps1 -SkipUpgrade -SkipChecks

.EXAMPLE
    # 使用国内镜像安装依赖
    powershell -ExecutionPolicy Bypass -File .\deploy\scripts\setup_env.ps1 -Mirror https://pypi.tuna.tsinghua.edu.cn/simple
#>
param(
    [string]$Python = "python",
    [string]$VenvDir = ".venv",
    [string]$Requirements = "requirements.txt",
    [string]$Mirror = "",
    [switch]$SkipUpgrade,
    [switch]$SkipChecks
)

$ErrorActionPreference = "Stop"

function Write-Step($text) { Write-Host "`n[setup] $text" -ForegroundColor Cyan }
function Write-Ok($text) { Write-Host "[setup] $text" -ForegroundColor Green }
function Write-Warn($text) { Write-Host "[setup] $text" -ForegroundColor Yellow }

$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $root

# ---------- 1. 检查 Python ----------
Write-Step "1/5 检查 Python"
$pyCmd = Get-Command $Python -ErrorAction SilentlyContinue
if (-not $pyCmd) {
    throw "未找到 $Python。请安装 Python 3.10+ 并勾选 Add to PATH，或用 -Python py 指定。"
}
$pyPath = $pyCmd.Source
$verText = & $pyPath -c "import sys; print('%d.%d.%d' % sys.version_info[:3])"
if ($LASTEXITCODE -ne 0) { throw "无法执行 $pyPath，请检查安装。" }
$ver = [version]$verText
if ($ver -lt [version]"3.10") {
    throw "Python 版本过低（当前 $verText），需要 3.10 及以上。"
}
Write-Ok "Python $verText（$pyPath）"

# ---------- 2. 虚拟环境 ----------
Write-Step "2/5 准备虚拟环境"
$venvPath = Join-Path $root $VenvDir
$venvPy = Join-Path $venvPath "Scripts\python.exe"
$pipAvailable = $true
if (Test-Path $venvPy) {
    Write-Ok "复用已有虚拟环境：$VenvDir"
} else {
    Write-Host "[setup] 创建虚拟环境（首次约 5–10 秒）……"
    & $pyPath -m venv $venvPath
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $venvPy)) {
        Write-Warn "标准方式创建失败（常见于受限环境无法写临时目录），改用不含 pip 的方式重试"
        Remove-Item $venvPath -Recurse -Force -ErrorAction SilentlyContinue
        & $pyPath -m venv --without-pip $venvPath
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path $venvPy)) {
            throw "虚拟环境创建失败。请确认磁盘可写，或手动执行：$pyPath -m venv $VenvDir"
        }
        $pipAvailable = $false
        Write-Warn "已创建不含 pip 的虚拟环境；需要安装第三方包时，请在普通环境重新运行本脚本"
    }
    Write-Ok "已创建：$VenvDir"
}

# ---------- 3. 升级 pip ----------
Write-Step "3/5 升级 pip"
if ($SkipUpgrade) {
    Write-Warn "已跳过（-SkipUpgrade）"
} elseif (-not $pipAvailable) {
    Write-Warn "当前虚拟环境没有 pip，跳过升级"
} else {
    & $venvPy -m pip install --upgrade pip --disable-pip-version-check 2>&1 | Select-Object -Last 3
    if ($LASTEXITCODE -eq 0) {
        Write-Ok "pip 已是最新可用版本"
    } else {
        Write-Warn "pip 升级失败（可能是网络问题），继续后续步骤"
    }
}

# ---------- 4. 安装依赖 ----------
Write-Step "4/5 安装依赖"
$reqPath = Join-Path $root $Requirements
if (-not (Test-Path $reqPath)) {
    Write-Warn "未找到 $Requirements，跳过依赖安装"
} else {
    $packages = @(Get-Content $reqPath -Encoding UTF8 | Where-Object { $_ -match '^\s*[^#\s]' })
    if ($packages.Count -eq 0) {
        Write-Ok "requirements.txt 中没有第三方依赖（本项目仅用标准库），跳过安装"
    } elseif (-not $pipAvailable) {
        Write-Warn "虚拟环境没有 pip，无法安装 requirements，请在普通环境重新运行本脚本"
    } else {
        Write-Host "[setup] 需要安装 $($packages.Count) 项："
        $packages | ForEach-Object { Write-Host "        $_" }
        $pipArgs = @("-m", "pip", "install", "-r", $reqPath, "--disable-pip-version-check")
        if ($Mirror) { $pipArgs += @("-i", $Mirror) }
        & $venvPy @pipArgs
        if ($LASTEXITCODE -ne 0) {
            throw "依赖安装失败。请检查网络或用 -Mirror 指定国内镜像。"
        }
        Write-Ok "依赖安装完成"
    }
}

# ---------- 5. 自检 ----------
Write-Step "5/5 环境自检"
if ($SkipChecks) {
    Write-Warn "已跳过（-SkipChecks）"
} elseif (Test-Path (Join-Path $root "cmy\cli.py")) {
    & $venvPy -m cmy.cli checks
    if ($LASTEXITCODE -ne 0) {
        Write-Warn "自检未全部通过，请查看 reports\self_check.md"
    } else {
        Write-Ok "自检通过"
    }
} else {
    Write-Warn "未找到 cmy 模块，跳过自检"
}

# ---------- 完成 ----------
Write-Host ""
Write-Host "================ 环境就绪 ================" -ForegroundColor Green
Write-Host "激活虚拟环境：" -ForegroundColor White
Write-Host "    .\$VenvDir\Scripts\Activate.ps1"
Write-Host "启动本地服务："
Write-Host "    python -m cmy.cli serve --port 8765"
Write-Host "运行自检："
Write-Host "    python -m cmy.cli checks"
Write-Host "==========================================" -ForegroundColor Green
