# start.ps1 - Launch the automation orchestrator for trading-tool.
#
# Resolves the project virtual environment's python.exe and runs the
# orchestrator as a plain script (no module imports, no cloning, no network
# besides the orchestrator's own gh/claude/reviewer calls).
#
# Usage:
#   .\tools\automation\start.ps1               # continuous loop
#   .\tools\automation\start.ps1 -Once         # process one queued issue
#   .\tools\automation\start.ps1 -DryRun       # read-only plan, no mutations
#
# Exit codes are propagated from the orchestrator:
#   0   success (or nothing to do)
#   1   startup/environment failure
#   2   run ended BLOCKED (manual inspection required)
#   130 interrupted by Ctrl+C

[CmdletBinding()]
param(
    [switch]$Once,
    [switch]$DryRun,
    [string]$Repo = "C:\Users\Eren\Desktop\trading-tool"
)

$ErrorActionPreference = "Stop"

if ($Once -and $DryRun) {
    Write-Error "start.ps1: -Once and -DryRun are mutually exclusive"
    exit 1
}

$repoPath = [System.IO.Path]::GetFullPath($Repo)
if (-not (Test-Path -LiteralPath $repoPath -PathType Container)) {
    Write-Error "start.ps1: repo path does not exist: $repoPath"
    exit 1
}

$python = Join-Path $repoPath ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) {
    Write-Error "start.ps1: virtual environment python not found: $python"
    exit 1
}

$orchestrator = Join-Path $repoPath "tools\automation\orchestrator.py"
if (-not (Test-Path -LiteralPath $orchestrator)) {
    Write-Error "start.ps1: orchestrator not found: $orchestrator"
    exit 1
}

$scriptArgs = @("$orchestrator", "--repo", "$repoPath")
if ($Once) { $scriptArgs += "--once" }
if ($DryRun) { $scriptArgs += "--dry-run" }

Write-Host "start.ps1: running from $repoPath (Once=$Once DryRun=$DryRun)"
Push-Location $repoPath
try {
    & $python @scriptArgs
    $exitCode = $LASTEXITCODE
} finally {
    Pop-Location
}

Write-Host "start.ps1: orchestrator exited with code $exitCode"
exit $exitCode
