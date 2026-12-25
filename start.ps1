$ErrorActionPreference = 'Stop'
$projectPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
Push-Location (Join-Path $PSScriptRoot 'Lattice')
try {
    if (Test-Path -LiteralPath $projectPython) {
        & $projectPython -u app.py @args
    }
    else {
        & python -u app.py @args
    }
    $applicationExitCode = $LASTEXITCODE
}
finally {
    Pop-Location
}
exit $applicationExitCode
