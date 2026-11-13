<#
.SYNOPSIS
    停止 start.ps1 启动的服务。

.DESCRIPTION
    先按 logs\server.pid 精确停止；PID 文件丢失时按监听端口兜底停止。
#>
param([int]$Port = 8765)

$ErrorActionPreference = "Continue"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$pidFile = Join-Path $root "logs\server.pid"
$stopped = $false

if (Test-Path $pidFile) {
    $serverPid = 0
    [void][int]::TryParse((Get-Content $pidFile -ErrorAction SilentlyContinue), [ref]$serverPid)
    if ($serverPid -gt 0) {
        $p = Get-Process -Id $serverPid -ErrorAction SilentlyContinue
        if ($p) {
            Stop-Process -Id $serverPid -Force -ErrorAction SilentlyContinue
            Write-Host "[stop] 已停止进程 PID $serverPid"
            $stopped = $true
        }
    }
    Remove-Item $pidFile -ErrorAction SilentlyContinue
}

$listener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
foreach ($l in $listener) {
    $ownerPid = $l.OwningProcess
    if ($ownerPid -gt 0) {
        Stop-Process -Id $ownerPid -Force -ErrorAction SilentlyContinue
        Write-Host "[stop] 端口 $Port 被占用，已停止 PID $ownerPid"
        $stopped = $true
    }
}

if (-not $stopped) {
    Write-Host "[stop] 没有发现正在运行的服务（端口 $Port）。"
} else {
    Write-Host "[stop] 完成。"
}
