# 停止现场演示后端：按端口清理（默认 8010）
#
# 用法：右键“使用 PowerShell 运行”，或双击同目录的 stop_demo.cmd
param(
  [int]$Port = 8010
)

$ErrorActionPreference = 'Stop'

$listeners = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if (-not $listeners) {
  Write-Host "[stop_demo] 端口 $Port 没有监听进程，已经是停止状态。"
  exit 0
}

$pids = $listeners.OwningProcess | Select-Object -Unique
foreach ($procId in $pids) {
  $proc = Get-Process -Id $procId -ErrorAction SilentlyContinue
  $name = if ($proc) { $proc.ProcessName } else { '?' }
  Write-Host "[stop_demo] 停止 PID $procId（$name）……"
  Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
}

Start-Sleep -Seconds 2
$left = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($left) {
  Write-Host "[stop_demo] 端口 $Port 仍被占用，请手动结束：$($left.OwningProcess | Select-Object -Unique)" -ForegroundColor Red
  exit 1
}

Write-Host "[stop_demo] 端口 $Port 已释放。"
