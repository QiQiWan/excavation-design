param(
    [ValidateSet("fast", "full-isolated")]
    [string]$Mode = "fast"
)

$ErrorActionPreference = "Stop"
$RootDir = Split-Path -Parent $PSScriptRoot
if (-not $env:PITGUARD_NUMERIC_THREADS) { $env:PITGUARD_NUMERIC_THREADS = "1" }
$env:OPENBLAS_NUM_THREADS = $env:PITGUARD_NUMERIC_THREADS
$env:OMP_NUM_THREADS = $env:PITGUARD_NUMERIC_THREADS
$env:MKL_NUM_THREADS = $env:PITGUARD_NUMERIC_THREADS
$env:NUMEXPR_NUM_THREADS = $env:PITGUARD_NUMERIC_THREADS
$env:VECLIB_MAXIMUM_THREADS = $env:PITGUARD_NUMERIC_THREADS
$env:PYTHONPATH = Join-Path $RootDir "services/api"

Push-Location $RootDir
try {
    python scripts/verify_current_version_contract.py
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    python -m compileall -q services/api/app
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    $testFiles = Get-ChildItem (Join-Path $RootDir "verification/tests") -Filter "test_*.py" -File | Sort-Object FullName
    if (-not $testFiles) { throw "No tests found under verification/tests." }
    if ($Mode -eq "fast") {
        python -m pytest -q verification/tests
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    else {
        foreach ($file in $testFiles) {
            Write-Host "`n==> $($file.FullName)"
            python -m pytest -q $file.FullName --maxfail=1
            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        }
    }
}
finally {
    Pop-Location
}
