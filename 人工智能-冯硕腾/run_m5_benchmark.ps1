$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $MyInvocation.MyCommand.Path
$repo = Split-Path -Parent $project
$env:PYTHONPATH = $project\src;$repo
Push-Location $project
try {
    python -m ai_book_engine.m1_cli m4-benchmark
    python scripts\m5_http_benchmark.py
}
finally {
    Pop-Location
}

