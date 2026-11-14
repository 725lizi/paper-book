# 校赛现场一键启动：演示后端（预加载两本真实书）+ 前端，自动开浏览器
$ErrorActionPreference = "Stop"
$root = "C:\Users\qq959\Projects\paper-book"
$py = "C:\Users\qq959\AppData\Local\Doubao\User Data\sandbox_runtime\bases\fa694f517e5995233c80a9a8db5212c2\python\python.exe"

# 若 8010 已在跑，先停掉，保证从干净记忆开始
$old = Get-NetTCPConnection -LocalPort 8010 -State Listen -ErrorAction SilentlyContinue
if ($old) { Stop-Process -Id $old.OwningProcess -Force; Start-Sleep -Seconds 2 }

# 1) 启动演示后端（混合方案：中文新产物、英文旧产物）
$be = Start-Process -FilePath $py -ArgumentList (Join-Path $root 'scripts\demo_server_mixed.py') `
  -WorkingDirectory $root -WindowStyle Hidden -PassThru
Write-Output "演示后端启动中（PID $($be.Id)），等待就绪……"

# 轮询 health，最多等 30 秒
$ready = $false
for ($i = 0; $i -lt 15; $i++) {
  Start-Sleep -Seconds 2
  try {
    $h = Invoke-RestMethod 'http://127.0.0.1:8010/health' -TimeoutSec 3
    if ($h.status -eq 'ok') { $ready = $true; break }
  } catch {}
}
if (-not $ready) { throw "演示后端 30 秒内未就绪，请查看 artifacts\ds3.err" }
Write-Output "演示后端就绪：两本真实书已预加载（demo_zh / demo_en）"

# 2) 启动前端（若 5173 已在跑就复用）
$feUp = Get-NetTCPConnection -LocalPort 5173 -State Listen -ErrorAction SilentlyContinue
if (-not $feUp) {
  $fe = Start-Process -FilePath 'npm.cmd' -ArgumentList 'run','dev' `
    -WorkingDirectory (Join-Path $root 'frontend') -WindowStyle Hidden -PassThru
  Write-Output "前端启动中（PID $($fe.Id)）……"
  for ($i = 0; $i -lt 15; $i++) {
    Start-Sleep -Seconds 2
    if (Get-NetTCPConnection -LocalPort 5173 -State Listen -ErrorAction SilentlyContinue) { break }
  }
}
Write-Output "前端就绪：http://localhost:5173"

# 3) 打开浏览器到阅读页
Start-Process 'http://localhost:5173/read'
Write-Output "已打开浏览器。触控页问答时，任务编号填 demo_zh（中文）或 demo_en（英文）。"
