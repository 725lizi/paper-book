# 校赛现场一键启动（可移植版）：演示后端 + 已构建前端，同源单端口，自动开浏览器
#
# 用法：右键“使用 PowerShell 运行”，或双击同目录的 start_demo.cmd
# 停止：stop_demo.ps1（同目录）
#
# 只依赖：本机 Python（带 fastapi/uvicorn）与 frontend/dist（不需要 Node/npm）
#
# 参数：-NoBrowser  只起服务，不打开浏览器（自动化/录屏准备时用）
param(
  [switch]$NoBrowser
)

$ErrorActionPreference = 'Stop'

$root = Split-Path $PSScriptRoot -Parent
$port = 8010
$url = "http://127.0.0.1:$port"
$logDir = Join-Path $root 'logs'
$outLog = Join-Path $logDir 'demo_server.out.log'
$errLog = Join-Path $logDir 'demo_server.err.log'

function Write-Step([string]$text) { Write-Host "[start_demo] $text" }

# ---------- 1) 找 Python：仓库 .venv → 便携 .python313 → py 启动器 → PATH ----------
function Test-Python([string]$exe, [string[]]$prefix = @()) {
  if (-not $exe) { return $false }
  if ($exe -eq 'py' -or $exe -eq 'python') {
    if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { return $false }
  } elseif (-not (Test-Path $exe)) {
    return $false
  }
  $callArgs = @()
  if ($prefix -and $prefix.Count -gt 0) { $callArgs += $prefix }
  $callArgs += @('-c', 'import fastapi, uvicorn')
  try {
    & $exe @callArgs *> $null
    return ($LASTEXITCODE -eq 0)
  } catch {
    return $false
  }
}

$candidates = @(
  @{ Exe = (Join-Path $root '.venv\Scripts\python.exe'); Prefix = @(); Label = '仓库 .venv' },
  @{ Exe = (Join-Path $root '.python313\python.exe');    Prefix = @(); Label = '仓库便携 .python313' },
  @{ Exe = 'py';  Prefix = @('-3.13'); Label = 'py -3.13' },
  @{ Exe = 'py';  Prefix = @('-3');    Label = 'py -3' },
  @{ Exe = 'python'; Prefix = @();     Label = 'PATH python' }
)

$python = $null
$pythonArgs = @()
$pythonLabel = ''
foreach ($item in $candidates) {
  if (Test-Python $item.Exe $item.Prefix) {
    $python = $item.Exe
    $pythonArgs = $item.Prefix
    $pythonLabel = $item.Label
    break
  }
}
if (-not $python) {
  Write-Host '[start_demo] 找不到可用的 Python（需要 fastapi/uvicorn）。' -ForegroundColor Red
  Write-Host '  建议在仓库根目录执行：' -ForegroundColor Yellow
  Write-Host '    python -m venv .venv' -ForegroundColor Yellow
  Write-Host '    .venv\Scripts\python -m pip install -r backend\requirements.txt -r 人工智能-冯硕腾\requirements.txt' -ForegroundColor Yellow
  exit 2
}
Write-Step "Python：$pythonLabel（$python $($pythonArgs -join ' ')）"

# ---------- 2) 资产检查：缺文件直接报绝对路径，不等到页面 500 ----------
$required = @(
  '人工智能-冯硕腾\artifacts\structured\story_state.json',
  '人工智能-冯硕腾\artifacts\m1\sample_book.json',
  '人工智能-冯硕腾\artifacts\samples\manifest.json',
  '人工智能-冯硕腾\artifacts\samples\page_01.png'
)
$missing = @()
foreach ($rel in $required) {
  $full = Join-Path $root $rel
  if (-not (Test-Path $full)) { $missing += $full }
}
if ($missing.Count -gt 0) {
  Write-Host '[start_demo] 资产检查未通过，缺少：' -ForegroundColor Red
  foreach ($path in $missing) { Write-Host "  - $path" -ForegroundColor Red }
  Write-Host '  见 docs\25日交付_单机启动与延迟口径.md 的“交付包资产清单”。' -ForegroundColor Yellow
  exit 2
}

$distIndex = Join-Path $root 'frontend\dist\index.html'
$hasDist = Test-Path $distIndex
if (-not $hasDist) {
  Write-Host '[start_demo] 注意：frontend\dist 未构建，本次只提供接口。' -ForegroundColor Yellow
  Write-Host '  构建一次（只需要有 Node 的机器）：npm --prefix frontend install; npm --prefix frontend run build' -ForegroundColor Yellow
}

# ---------- 3) 清理旧进程，保证从干净状态开始 ----------
$old = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
if ($old) {
  foreach ($procId in ($old.OwningProcess | Select-Object -Unique)) {
    Write-Step "端口 $port 被 PID $procId 占用，先停掉"
    Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
  }
  Start-Sleep -Seconds 2
}

New-Item -ItemType Directory -Force -Path $logDir | Out-Null
if (Test-Path $outLog) { Remove-Item $outLog -Force -ErrorAction SilentlyContinue }
if (Test-Path $errLog) { Remove-Item $errLog -Force -ErrorAction SilentlyContinue }

# ---------- 4) 起演示后端 ----------
$serverArgs = @()
if ($pythonArgs) { $serverArgs += $pythonArgs }
$serverArgs += @((Join-Path $PSScriptRoot 'demo_server.py'), '--host', '127.0.0.1', '--port', $port)

Write-Step "启动演示后端……（日志：$outLog）"
$server = Start-Process -FilePath $python -ArgumentList $serverArgs -WorkingDirectory $root `
  -WindowStyle Hidden -PassThru -RedirectStandardOutput $outLog -RedirectStandardError $errLog

# 现场笔记本上浏览器/IDE 会抢 CPU，把演示服务提一点优先级，减少“识别跟不上”的抖动
try { (Get-Process -Id $server.Id).PriorityClass = 'AboveNormal' } catch { }

# ---------- 5) 轮询 /health ----------
$ready = $false
for ($i = 0; $i -lt 60; $i++) {
  Start-Sleep -Milliseconds 500
  if ($server.HasExited) { break }
  try {
    $health = Invoke-RestMethod "$url/health" -TimeoutSec 2
    if ($health.status -eq 'ok') { $ready = $true; break }
  } catch { }
}
if (-not $ready) {
  Write-Host '[start_demo] 后端 30 秒内未就绪。' -ForegroundColor Red
  if (Test-Path $errLog) {
    Write-Host '--- 错误日志（末尾 20 行）---' -ForegroundColor Yellow
    Get-Content $errLog -Tail 20
  }
  Write-Host '--- 输出日志（末尾 20 行）---' -ForegroundColor Yellow
  if (Test-Path $outLog) { Get-Content $outLog -Tail 20 }
  exit 3
}

Write-Step "后端就绪：$url （PID $($server.Id)）"
Write-Step "延迟统计：$url/api/latency/summary"

# ---------- 6) 打开浏览器 ----------
# 地址带上构建号做缓存击穿：浏览器按“完整 URL”缓存，带新参数的地址一定不会被
# 旧缓存命中，避免出现“改了代码，页面还是几天前那个”的情况。
$buildId = ''
$versionFile = Join-Path $root 'frontend\dist\version.json'
if (Test-Path $versionFile) {
  try {
    $buildId = (Get-Content $versionFile -Raw -Encoding UTF8 | ConvertFrom-Json).version
  } catch { $buildId = '' }
}
if (-not $buildId) { $buildId = (Get-Date -Format 'yyyyMMddHHmmss') }
$pageUrl = "$url/read?v=$buildId"

if ($hasDist) {
  if (-not $NoBrowser) {
    Start-Process $pageUrl
    Write-Step "已打开 $pageUrl （构建号 $buildId）"
    Write-Step '如果页面右上角没有显示“页面版本”，说明你打开的是旧标签页：关掉它，用上面这个带 ?v= 的地址重开。'
    Write-Step '语音问答：点“语音提问”→说话→“停止并识别”，回答会自动播报并记录首音延迟。'
  } else {
    Write-Step "已跳过打开浏览器（-NoBrowser），页面地址：$pageUrl （构建号 $buildId）"
  }
} else {
  Write-Host "[start_demo] 未打开浏览器：没有 frontend\dist。可先用 npm --prefix frontend run dev（5173）联调。" -ForegroundColor Yellow
}
