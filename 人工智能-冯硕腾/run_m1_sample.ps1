$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $MyInvocation.MyCommand.Path
$env:PYTHONPATH = Join-Path $project 'src'
Push-Location $project
try {
    python -m ai_book_engine.m1_cli sample
}
finally {
    Pop-Location
}

