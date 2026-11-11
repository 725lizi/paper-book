<#
.SYNOPSIS
    一键启动纸书智伴 M0 本地服务（mock API + 设备探针页），并自动打开浏览器。

.DESCRIPTION
    1) 优先使用本目录 .venv 里的 Python，没有才用 PATH 上的 python；
    2) 检查 Python 版本（>=3.10）与端口占用；
    3) 后台启动 mock 服务，日志写 logs\server.out.log / server.err.log；
    4) 轮询 /health，再确认首页能返回 probe.js（防止"健康但页面 404"）；
    5) 打开默认浏览器到探针页；失败时打印日志并清理进程。

    参数名用 -Address 而不是 -Host：$Host 是 PowerShell 的只读自动变量，
    同名参数会互相干扰。默认只监听 127.0.0.1，符合"本机浏览器演示"的形态；
    确实要让同网段设备访问时再传 -Address 0.0.0.0（麦克风在局域网 http 下会被浏览器禁用）。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\deploy\scripts\start.ps1
    powershell -ExecutionPolicy Bypass -File .\deploy\scripts\start.ps1 -Port 9000 -NoBrowser
    powershell -ExecutionPolicy Bypass -File .\deploy\scripts\start.ps1 -Address 0.0.0.0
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

# 交付包零第三方依赖：venv 只是隔离环境，不是必需品。
# 先找 .venv 是为了让"装了依赖的同学"和"什么都没装的同学"都能一键跑。
$venvPython = Join-Path $root ".venv\Scripts\python.exe"
$python = $null
if (Test-Path $venvPython) {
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
if ($ok) {
    # 健康检查通过不代表页面能打开（静态路由/路径改动都可能坏），再验一次首页。
    try {
        $page = Invoke-WebRequest -Uri "$base/" -TimeoutSec 3 -UseBasicParsing
        $pageOk = ($page.StatusCode -eq 200) -and ($page.Content -match "probe\.js")
    } catch {
        $pageOk = $false
    }
}

if (-not $ok -or -not $pageOk) {
    Write-Host "[start] 启动校验失败，进程输出如下：" -ForegroundColor Red
    if (Test-Path $errLog) { Get-Content $errLog -Tail 30 }
    if (Test-Path $outLog) { Get-Content $outLog -Tail 30 }
    if (Get-Process -Id $serverPid -ErrorAction SilentlyContinue) {
        Stop-Process -Id $serverPid -Force -ErrorAction SilentlyContinue
    }
    Remove-Item $pidFile -ErrorAction SilentlyContinue
    throw "启动失败：/health 或首页不可用，请检查上面的日志。"
}

Write-Host ""
Write-Host "  设备探针页 : $base/" -ForegroundColor Green
Write-Host "  健康检查   : $base/health" -ForegroundColor Green
Write-Host "  服务版本   : $($health.version)   PID: $serverPid" -ForegroundColor Green
Write-Host "  日志       : logs\server.out.log / logs\server.err.log" -ForegroundColor DarkGray
Write-Host "  停止服务   : powershell -File deploy\scripts\stop.ps1" -ForegroundColor DarkGray
if ($Address -eq "0.0.0.0") {
    Write-Host "  局域网访问 : http://<本机IP>:$Port/（麦克风需要 HTTPS 或浏览器白名单）" -ForegroundColor DarkGray
}
Write-Host ""

if (-not $NoBrowser) {
    Start-Process $base | Out-Null
}
