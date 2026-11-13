<#
.SYNOPSIS
    运行浏览器端自动测试（无头 Edge），结果写入 logs\autotest_result.json。

.DESCRIPTION
    自动完成：启动本地服务 → 无头 Edge 打开 autotest.html → 等待结果写回 →
    关闭浏览器与服务 → 打印结果文件路径。
    需要 Edge；受限运行环境可能无法启动浏览器，此时会给出提示。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\deploy\scripts\run_autotest.ps1
    powershell -ExecutionPolicy Bypass -File .\deploy\scripts\run_autotest.ps1 -Port 8797
#>
param(
    [int]$Port = 8795,
    [int]$TimeoutSeconds = 60
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$logs = Join-Path $root "logs"
$resultFile = Join-Path $logs "autotest_result.json"

$edgeCandidates = @(@(
    (Get-Command msedge -ErrorAction SilentlyContinue).Source,
    "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    "C:\Program Files\Microsoft\Edge\Application\msedge.exe"
) | Where-Object { $_ -and (Test-Path $_) })
if ($edgeCandidates.Count -eq 0) { throw "未找到 msedge。" }
$edge = [string]$edgeCandidates[0]

Remove-Item $resultFile -Force -ErrorAction SilentlyContinue
& (Join-Path $PSScriptRoot "start.ps1") -NoBrowser -Port $Port | Out-Null
$base = "http://127.0.0.1:$Port"

$ok = $false
for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Milliseconds 250
    try { $h = Invoke-RestMethod "$base/health" -TimeoutSec 2; if ($h.ok) { $ok = $true; break } } catch { }
}
if (-not $ok) { throw "本地服务未启动，请先检查 logs\server.err.log" }

$profile = Join-Path $logs "tmp\edge-autotest"
New-Item -ItemType Directory -Force -Path $profile | Out-Null
$proc = Start-Process -FilePath $edge -ArgumentList @(
    "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
    "--user-data-dir=$profile", "--autoplay-policy=no-user-gesture-required",
    "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream",
    "$base/autotest.html"
) -PassThru

$deadline = (Get-Date).AddSeconds($TimeoutSeconds)
while ((Get-Date) -lt $deadline -and -not (Test-Path $resultFile)) { Start-Sleep -Milliseconds 500 }

cmd /c "taskkill /PID $($proc.Id) /T /F" 2>&1 | Out-Null
& (Join-Path $PSScriptRoot "stop.ps1") -Port $Port | Out-Null

if (Test-Path $resultFile) {
    Write-Host "[autotest] 完成：$resultFile" -ForegroundColor Green
    $data = Get-Content $resultFile -Raw -Encoding UTF8 | ConvertFrom-Json
    foreach ($k in $data.results.PSObject.Properties.Name) {
        $v = $data.results.$k
        Write-Host ("  {0}: {1} {2}" -f $k, $v.value, $v.unit)
    }
} else {
    Write-Host "[autotest] 未拿到结果：当前环境可能无法启动浏览器，请换普通终端重试。" -ForegroundColor Yellow
    exit 2
}
