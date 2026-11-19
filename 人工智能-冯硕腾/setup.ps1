$ErrorActionPreference = "Stop"
$project = Split-Path -Parent $MyInvocation.MyCommand.Path
$venvPython = Join-Path $project ".venv\Scripts\python.exe"

Push-Location $project
try {
    if (-not (Test-Path $venvPython)) {
        python -m venv .venv
    }
    & $venvPython -m pip install --upgrade pip
    & $venvPython -m pip install -r requirements.txt
    & $venvPython -m pip install -r (Join-Path $project '..\backend\requirements.txt')
    & $venvPython .\models\download_models.py --all --workers 8
    Write-Host "环境与模型已就绪。现在运行："
    Write-Host "powershell -ExecutionPolicy Bypass -File .\run_demo.ps1"
}
finally {
    Pop-Location
}

