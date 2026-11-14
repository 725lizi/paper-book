$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $MyInvocation.MyCommand.Path
$repo = Split-Path -Parent $project
$venvPython = Join-Path $project '.venv\Scripts\python.exe'
$sharedVenv = Join-Path (Split-Path $repo -Parent) 'venv'
$sharedSite = Join-Path $sharedVenv 'Lib\site-packages'
$python = if (Test-Path $venvPython) { $venvPython } else { 'python' }
$extraPath = if (Test-Path $sharedSite) { ";$sharedSite" } else { '' }
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONPATH = "$(Join-Path $project 'src');$repo$extraPath"

Push-Location $project
try {
    & $python -m unittest discover -s tests -v
    if ($LASTEXITCODE -ne 0) { throw 'unit tests failed' }
    & $python scripts\benchmark_official_qa.py --package-root $project --output-dir (Join-Path $project 'artifacts\official')
    if ($LASTEXITCODE -ne 0) { throw 'official QA benchmark failed' }
    & $python scripts\generate_defense_assets.py --package-root $project
    if ($LASTEXITCODE -ne 0) { throw 'defense asset generation failed' }
    Write-Host 'Defense checks passed.'
}
finally {
    Pop-Location
}
