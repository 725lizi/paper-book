<#
.SYNOPSIS
    一键启动纸书智伴 M4 单机服务（mock API + 设备探针页），并自动打开本机浏览器。

.DESCRIPTION
    1) 优先使用本目录 .venv 里的 Python，没有才用 PATH 上的 python；
    2) 检查 Python 版本（>=3.10）与端口占用；
    3) 后台启动 mock 服务，日志写 logs\server.out.log / server.err.log；
    4) 轮询 /health，再确认首页能返回 probe.js（防止"健康但页面 404"）；
    5) 打开默认浏览器到探针页；失败时打印日志并清理进程。

    参数名用 -Address 而不是 -Host：$Host 是 PowerShell 的只读自动变量，
    同名参数会互相干扰。官方演示形态是单机：默认只监听 127.0.0.1，后端与页面
    同源，不依赖第二台设备。传 -Address 0.0.0.0 只用于排障，浏览器会因非安全
    上下文禁用麦克风，不要作为演示形态。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\deploy\scripts\start.ps1
    powershell -ExecutionPolicy Bypass -File .\deploy\scripts\start.ps1 -Port 9000 -NoBrowser
#>
param(
    [int]$Port = 8765,
    [string]$Address = "127.0.0.1",
    [switch]$NoBrowser,
    [switch]$Quiet,
    [int]$WaitSeconds = 10
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if (-not (Test-Path (Join-Path $root "cmy\cli.py"))) {
    throw "找不到 cmy\cli.py。请确认本脚本位于「电子-崔铭阳\deploy\scripts\」下。"
}

# 读取项目根目录 .env（已 gitignore），方便双击启动时带上 API Key。
# 已存在的系统环境变量优先，不会被 .env 覆盖。
$envFile = Join-Path $root ".env"
if (Test-Path $envFile) {
    try {
        foreach ($line in Get-Content $envFile -Encoding UTF8) {
            if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$') {
                $name = $matches[1]
                $value = $matches[2].Trim()
                if (($value.StartsWith('"') -and $value.EndsWith('"')) -or ($value.StartsWith("'") -and $value.EndsWith("'"))) {
                    $value = $value.Substring(1, $value.Length - 2)
                }
                if (-not [Environment]::GetEnvironmentVariable($name)) {
                    Set-Item -Path ("Env:" + $name) -Value $value
                }
            }
        }
    } catch {
        Write-Host "[start] 读取 .env 失败（忽略）：$($_.Exception.Message)" -ForegroundColor Yellow
    }
}

# 优先用项目内便携 Python 3.13（真实语音依赖需要），其次 .venv，最后 PATH。
# .python313 由 setup_real_voice.ps1 / 现场环境脚本生成，不进仓库。
$portablePython = Join-Path $root ".python313\python.exe"
$venvPython = Join-Path $root ".venv\Scripts\python.exe"
$python = $null
if (Test-Path $portablePython) {
    $python = $portablePython
} elseif (Test-Path $venvPython) {
    $python = $venvPython
} else {
    $python = (Get-Command python -ErrorAction SilentlyContinue).Source
}
if (-not $python) {
    throw "未找到 python，请先安装 Python 3.10+ 并加入 PATH，或在交付根目录创建 .venv。"
}

$ver = & $python -c "import sys; print('%d.%d' % sys.version_info[:2])"
$parts = $ver.Trim().Split(".")
if ([int]$parts[0] -lt 3 -or ([int]$parts[0] -eq 3 -and [int]$parts[1] -lt 10)) {
    throw "Python 版本过低（当前 $ver），需要 3.10+。"
}

$listener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($listener) {
    $owner = ($listener | Select-Object -First 1).OwningProcess
    throw "端口 $Port 已被占用（PID $owner）。先运行 stop.ps1，或换一个端口：-Port 9000"
}

$logDir = Join-Path $root "logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$outLog = Join-Path $logDir "server.out.log"
$errLog = Join-Path $logDir "server.err.log"
$pidFile = Join-Path $logDir "server.pid"

$argLine = "-m cmy.cli serve --host $Address --port $Port --log-dir `"$logDir`""
if ($Quiet) { $argLine += " --quiet" }

Write-Host "[start] Python : $python ($ver)"
Write-Host "[start] 启动 mock 服务：$python $argLine"
# 用 UseShellExecute 启动：不继承当前控制台的句柄，启动脚本立即返回，
# 关闭终端也不会带走服务；日志由服务进程内 --log-dir 写入。
$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = $python
$psi.Arguments = $argLine
$psi.WorkingDirectory = $root
$psi.UseShellExecute = $true
$psi.WindowStyle = "Hidden"
$proc = [System.Diagnostics.Process]::Start($psi)
if (-not $proc) { throw "启动进程失败。可手动运行：python -m cmy.cli serve --port $Port --log-dir `"$logDir`"" }
$serverPid = $proc.Id
Set-Content -Path $pidFile -Value $serverPid -Encoding ascii

$base = "http://127.0.0.1:$Port"
$ok = $false
$health = $null
$deadline = (Get-Date).AddSeconds($WaitSeconds)
while ((Get-Date) -lt $deadline) {
    Start-Sleep -Milliseconds 250
    try {
        $health = Invoke-RestMethod -Uri "$base/health" -TimeoutSec 2
        if ($health.ok) { $ok = $true; break }
    } catch { }
    if (-not (Get-Process -Id $serverPid -ErrorAction SilentlyContinue)) { break }
}

$pageOk = $false
$configOk = $false
$mode = ""
if ($ok) {
    # 健康检查通过不代表页面能打开（静态路由/路径改动都可能坏），再验一次首页。
    try {
        $page = Invoke-WebRequest -Uri "$base/" -TimeoutSec 3 -UseBasicParsing
        $pageOk = ($page.StatusCode -eq 200) -and ($page.Content -match "probe\.js")
    } catch {
        $pageOk = $false
    }
    # 单机形态校验：后端与页面必须同源，配置必须明确 single-machine。
    if ($pageOk) {
        try {
            $cfg = Invoke-RestMethod -Uri "$base/api/config" -TimeoutSec 3
            $mode = [string]$cfg.mode
            $configOk = ($mode -eq "single-machine")
        } catch {
            $configOk = $false
        }
    }
}

if (-not $ok -or -not $pageOk -or -not $configOk) {
    Write-Host "[start] 启动校验失败，进程输出如下：" -ForegroundColor Red
    if (Test-Path $errLog) { Get-Content $errLog -Tail 30 }
    if (Test-Path $outLog) { Get-Content $outLog -Tail 30 }
    if (Get-Process -Id $serverPid -ErrorAction SilentlyContinue) {
        Stop-Process -Id $serverPid -Force -ErrorAction SilentlyContinue
    }
    Remove-Item $pidFile -ErrorAction SilentlyContinue
    if ($ok -and -not $pageOk) { throw "启动失败：服务健康但首页不可用，请检查上面的日志。" }
    if ($ok -and $pageOk -and -not $configOk) { throw "启动失败：/api/config 不是单机模式（mode=$mode）。" }
    throw "启动失败：/health 或首页不可用，请检查上面的日志。"
}

Write-Host ""
Write-Host "  运行形态   : 单机（后端与网页同源，模式 $mode）" -ForegroundColor Green
Write-Host "  设备探针页 : $base/" -ForegroundColor Green
Write-Host "  健康检查   : $base/health" -ForegroundColor Green
Write-Host "  服务版本   : $($health.version)   PID: $serverPid" -ForegroundColor Green
Write-Host "  日志       : logs\server.out.log / logs\server.err.log" -ForegroundColor DarkGray
Write-Host "  停止服务   : powershell -File deploy\scripts\stop.ps1" -ForegroundColor DarkGray
if ($Address -eq "0.0.0.0" -or $Address -eq "::") {
    Write-Host "  注意       : 当前不在回环地址，浏览器会禁用麦克风；官方演示请用默认 127.0.0.1。" -ForegroundColor Yellow
}
Write-Host ""

if (-not $NoBrowser) {
    Start-Process $base | Out-Null
}
