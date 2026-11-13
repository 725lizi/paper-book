param(
    [Parameter(Mandatory = $true)]
    [string]$InputPath,
    [string]$OutputDir = 'artifacts/m1'
)

$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $MyInvocation.MyCommand.Path
$env:PYTHONPATH = Join-Path $project 'src'
Push-Location $project
try {
    python -m ai_book_engine.m1_cli ingest --input $InputPath --output-dir $OutputDir
}
finally {
    Pop-Location
}

