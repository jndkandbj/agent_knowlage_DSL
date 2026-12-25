[CmdletBinding()]
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$AppArguments
)

$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
$latticeRoot = Join-Path $projectRoot 'Lattice'
$appPath = Join-Path $latticeRoot 'app.py'
$statePath = Join-Path $projectRoot '.lattice-service.json'
$projectPython = Join-Path $projectRoot '.venv\Scripts\python.exe'

function Get-CommandLine([int]$ProcessId) {
    try { return (Get-CimInstance Win32_Process -Filter "ProcessId = $ProcessId" -ErrorAction Stop).CommandLine }
    catch { return $null }
}

function Stop-PreviousLatticeService {
    $candidateIds = @()
    $statePid = 0
    if (Test-Path -LiteralPath $statePath -PathType Leaf) {
        try {
            $state = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json
            if ($null -ne $state.pid) { $statePid = [int]$state.pid }
        }
        catch { Write-Host "Previous service state file is unreadable. Scanning this project process." }
    }

    if ($statePid -gt 0) {
        $commandLine = Get-CommandLine $statePid
        if ($commandLine -and $commandLine.IndexOf($appPath, [System.StringComparison]::OrdinalIgnoreCase) -ge 0) {
            $candidateIds = @($statePid)
        }
        elseif ($commandLine) {
            throw "The saved service PID does not belong to this project. Startup stopped for safety."
        }
    }
    else {
        $matches = @(Get-CimInstance Win32_Process -ErrorAction Stop |
            Where-Object {
                $_.Name -in @('python.exe', 'pythonw.exe') -and
                $_.CommandLine -and
                $_.CommandLine.IndexOf($appPath, [System.StringComparison]::OrdinalIgnoreCase) -ge 0
            })
        if ($matches.Count -gt 1) {
            throw "Multiple project service processes were found. Close the old service manually, then start again."
        }
        if ($matches.Count -eq 1) { $candidateIds = @([int]$matches[0].ProcessId) }
    }

    foreach ($processId in $candidateIds) {
        if ($processId -eq $PID) { continue }
        $process = Get-Process -Id $processId -ErrorAction SilentlyContinue
        if ($null -eq $process) { continue }
        Write-Host "Stopping previous Lattice service PID $processId"
        Stop-Process -Id $processId -ErrorAction Stop
        Wait-Process -Id $processId -Timeout 10 -ErrorAction SilentlyContinue
        if (Get-Process -Id $processId -ErrorAction SilentlyContinue) {
            throw "Previous service PID $processId did not exit within 10 seconds. Close it manually, then start again."
        }
    }
    Remove-Item -LiteralPath $statePath -Force -ErrorAction SilentlyContinue
}

Stop-PreviousLatticeService
$applicationExitCode = 1
$python = if (Test-Path -LiteralPath $projectPython -PathType Leaf) { $projectPython } else { 'python' }
$arguments = @('-u', $appPath) + @($AppArguments)

Push-Location $latticeRoot
try {
    $oldStatePath = $env:LATTICE_SERVICE_STATE
    $env:LATTICE_SERVICE_STATE = $statePath
    try {
        & $python @arguments
        $applicationExitCode = $LASTEXITCODE
    }
    finally {
        if ($null -eq $oldStatePath) { Remove-Item Env:LATTICE_SERVICE_STATE -ErrorAction SilentlyContinue }
        else { $env:LATTICE_SERVICE_STATE = $oldStatePath }
    }
}
finally {
    Pop-Location
    Remove-Item -LiteralPath $statePath -Force -ErrorAction SilentlyContinue
}
exit $applicationExitCode

