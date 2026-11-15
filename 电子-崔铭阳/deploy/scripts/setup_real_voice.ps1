<#
.SYNOPSIS
    安装可选真实语音依赖（Vosk 离线 ASR + edge-tts 在线 TTS），并下载中文小模型。

.DESCRIPTION
    1) 优先用交付目录 .venv 里的 Python，没有则用 PATH 上的 python；
    2) 要求 Python 3.12/3.13（3.14 缺 cffi/aiohttp 轮子，会直接报错并给建议）；
    3) pip 安装 vosk、edge-tts（Vosk 会带 cffi/requests）；
    4) 下载 vosk-model-small-cn-0.22 到 models\，已存在则跳过；
    5) 校验 import 与模型目录，打印下一步；
    6) 不修改 configs/real_voice.json，需要你手动把 enabled 改成 true。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\deploy\scripts\setup_real_voice.ps1
    powershell -ExecutionPolicy Bypass -File .\deploy\scripts\setup_real_voice.ps1 -SkipModel
#>
param(
    [switch]$SkipModel,
    [switch]$ForceDownload
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if (-not (Test-Path (Join-Path $root "cmy\voice"))) {
    throw "找不到 cmy\voice。请确认本脚本位于「电子-崔铭阳\deploy\scripts\」下。"
}

# pip 默认把临时文件放系统 Temp；受限/低权限环境可能不可写，统一指到项目 logs\tmp。
$tmp = Join-Path $root "logs\tmp"
New-Item -ItemType Directory -Force -Path $tmp | Out-Null
$env:TMP = $tmp
$env:TEMP = $tmp

$portablePython = Join-Path $root ".python313\python.exe"
$venvPython = Join-Path $root ".venv\Scripts\python.exe"
if (Test-Path $portablePython) {
    $python = $portablePython
} elseif (Test-Path $venvPython) {
    $python = $venvPython
} else {
    $python = (Get-Command python -ErrorAction SilentlyContinue).Source
}
if (-not $python) {
    throw "未找到 python。请先安装 Python 3.12/3.13 并加入 PATH，或在交付根目录创建 .venv。"
}

# 便携 Python 用 _pth 隔离，补一个 sitecustomize 让 cmy 能被导入。
if ($python -eq $portablePython) {
    $siteDir = Join-Path $root ".python313\Lib\site-packages"
    New-Item -ItemType Directory -Force -Path $siteDir | Out-Null
    $siteCustomize = Join-Path $siteDir "sitecustomize.py"
    @('import sys', ('sys.path.insert(0, r"' + $root + '")')) | Set-Content $siteCustomize -Encoding utf8
}

Write-Host "[real-voice] Python: $python"
$ver = (& $python -c "import sys; print('%d.%d' % sys.version_info[:2])").Trim()
Write-Host "[real-voice] 版本: $ver"
$parts = $ver.Split(".")
if (([int]$parts[0] -eq 3 -and [int]$parts[1] -ge 14)) {
    throw @"
当前 Python $ver 暂时装不上真实语音依赖：
  - vosk 依赖 cffi，cffi 还没有 Python $ver 的 Windows 轮子；
  - edge-tts 依赖 aiohttp，aiohttp 也没有 Python $ver 的轮子。
请用 Python 3.12 或 3.13 重建 .venv，例如：
  py -3.13 -m venv .venv
  .\.venv\Scripts\python.exe -m pip install -U pip
然后重新运行本脚本。mock 演示不受影响，仍可用现在的 Python 3.14。
"@
}

Write-Host "[real-voice] 安装 vosk 与 edge-tts ..."
& $python -m pip install --disable-pip-version-check --no-cache-dir --no-warn-script-location -i https://mirrors.aliyun.com/pypi/simple vosk edge-tts
if ($LASTEXITCODE -ne 0) {
    throw "pip 安装失败。检查网络或 pip 源后重试。"
}

& $python -c "import vosk, edge_tts; print('[real-voice] import 通过：vosk + edge_tts')"
if ($LASTEXITCODE -ne 0) {
    throw "vosk / edge_tts 导入失败：可能是 Python 版本与轮子不兼容，请把上面的报错发出来。"
}

$modelDir = Join-Path $root "models\vosk-model-small-cn-0.22"
if ($SkipModel) {
    Write-Host "[real-voice] 已跳过模型下载（-SkipModel）。"
} elseif ((Test-Path (Join-Path $modelDir "am")) -and (-not $ForceDownload)) {
    Write-Host "[real-voice] 模型已存在：$modelDir"
} else {
    $modelsRoot = Join-Path $root "models"
    New-Item -ItemType Directory -Force -Path $modelsRoot | Out-Null
    $zipPath = Join-Path $modelsRoot "vosk-model-small-cn-0.22.zip"
    $urls = @(
        "https://gh-proxy.com/https://raw.githubusercontent.com/kercre123/vosk-models/main/vosk-model-small-cn-0.22.zip",
        "https://alphacephei.com/vosk/models/vosk-model-small-cn-0.22.zip"
    )
    $downloaded = $false
    foreach ($url in $urls) {
        Write-Host "[real-voice] 下载模型（约 42MB）：$url"
        try {
            Invoke-WebRequest -Uri $url -OutFile $zipPath -UseBasicParsing -TimeoutSec 600
            if ((Test-Path $zipPath) -and ((Get-Item $zipPath).Length -gt 10000000)) {
                $downloaded = $true
                break
            }
        } catch {
            Write-Host "[real-voice] 该源失败，换下一个：$($_.Exception.Message)" -ForegroundColor Yellow
        }
    }
    if (-not $downloaded) {
        throw "模型下载失败。可手动下载 vosk-model-small-cn-0.22.zip 后解压到 models\vosk-model-small-cn-0.22。"
    }
    if (Test-Path $modelDir) { Remove-Item $modelDir -Recurse -Force }
    Write-Host "[real-voice] 解压到 $modelDir ..."
    Expand-Archive -Path $zipPath -DestinationPath $modelsRoot -Force
    Remove-Item $zipPath -Force -ErrorAction SilentlyContinue
}

if (-not (Test-Path (Join-Path $modelDir "am\final.mdl"))) {
    throw "模型目录不完整：$modelDir。请重新运行本脚本，或手动解压模型。"
}
Write-Host "[real-voice] 模型就绪：$modelDir" -ForegroundColor Green
Write-Host ""
Write-Host "下一步：" -ForegroundColor Green
Write-Host "  1) 编辑 configs\real_voice.json，把 ""enabled"" 改成 true；"
Write-Host "  2) 重新启动 start.cmd，页面「真实语音开关」应显示 开、依赖状态 就绪；"
Write-Host "  3) 前 2 次是预热，之后测量才计入 real 达标比例。"
Write-Host "  注意：Vosk 离线识别，edge-tts 需要联网；没网时页面会提示并回退 mock。"
