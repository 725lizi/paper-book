<#
.SYNOPSIS
    在「普通终端」里复验设备探针页能否正常渲染（生成 reports\probe.png）。

.DESCRIPTION
    本脚本只做一件事：调用 Python 侧已验证的浏览器检查（python -m cmy.cli browser-check）。
    这样"启动服务 + 无头 Edge + 截图 + 就绪标记"只有一份实现，避免 PowerShell 里再写一遍。
    退出码：0=通过；1=未通过；2=当前终端无法启动浏览器（常见于远程/受限会话），请换普通窗口。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\deploy\scripts\verify_browser.ps1
#>
param([switch]$NoPause)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$python = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $python) { throw "未找到 python。" }

Push-Location $root
try {
    Write-Host "[verify] 调用 python -m cmy.cli browser-check ……"
    & $python -m cmy.cli browser-check
    $code = $LASTEXITCODE
    switch ($code) {
        0 { Write-Host "[verify] 通过：探针页可正常渲染，截图见 reports\probe.png" -ForegroundColor Green }
        2 { Write-Host "[verify] 当前终端无法启动浏览器。请打开普通 PowerShell 窗口再运行一次。" -ForegroundColor Yellow }
        default { Write-Host "[verify] 未通过：请打开 http://127.0.0.1:8765/ 手动检查浏览器控制台。" -ForegroundColor Red }
    }
    if (-not $NoPause) { Write-Host "[verify] 结束（退出码 $code）。" }
    exit $code
}
finally {
    Pop-Location
}
