# start.ps1 - Launch the automation orchestrator for trading-tool (V2.2).
#
# Resolves the project virtual environment's python.exe and runs the
# orchestrator as a plain script (no module imports, no cloning, no network
# besides the orchestrator's own gh/claude/reviewer calls).
#
# Usage:
#   .\tools\automation\start.ps1                  # continuous run, no USD caps
#   .\tools\automation\start.ps1 -PerCallBudgetUsd 10 -TotalRunBudgetUsd 40
#   .\tools\automation\start.ps1 -Once            # process one queued issue
#   .\tools\automation\start.ps1 -DryRun          # read-only plan, no mutations
#   .\tools\automation\start.ps1 -PerCallBudgetUsd 10 -TotalRunBudgetUsd 40 `
#       -ShutdownAfterRun -ShutdownDelaySeconds 120
#
# Exit codes are propagated from the orchestrator:
#   0   success (or nothing to do)
#   1   startup/environment failure
#   2   run ended BLOCKED (manual inspection required)
#   130 interrupted by Ctrl+C
#
# Optional estimated-USD caps (V2.2):
#   -PerCallBudgetUsd / -TotalRunBudgetUsd are OPTIONAL. When given they must
#   be finite positive numbers and -PerCallBudgetUsd must not exceed
#   -TotalRunBudgetUsd. When omitted, the values are left unset so the
#   orchestrator falls back to the (nullable) policy values; a null policy
#   value means "unlimited by the orchestrator" and no --max-budget-usd is
#   passed to Claude. Reported total_cost_usd remains fail-closed telemetry
#   (list-price estimation, not provider invoice certainty). Explicit values
#   are passed through to the orchestrator; omitted values are never turned
#   into CLI arguments.
#
#   NOTE: an unbound [double] parameter is 0.0 in PowerShell, not $null, so
#   "was the parameter given?" is detected with $PSBoundParameters, never by
#   comparing the value to $null.
#
# Optional delayed Windows shutdown (V2.2):
#   -ShutdownAfterRun is opt-in (default off) and incompatible with -Once and
#   -DryRun. -ShutdownDelaySeconds must be a bounded positive integer
#   (1..86400; default 120). Shutdown is scheduled ONLY after the continuous
#   orchestrator process has exited with a known code: exit 0 (normal
#   completion / queue exhaustion / READY_FOR_HUMAN) or exit 2 (runtime
#   BLOCKED) may schedule so an unattended laptop does not stay on all night.
#   Exit 130 (Ctrl+C) and exit 1 (startup/environment failure) NEVER schedule
#   a shutdown. The exact reason, the delay, and the recovery command
#   `shutdown.exe /a` are printed before scheduling; the original orchestrator
#   exit code is preserved.

[CmdletBinding()]
param(
    [switch]$Once,
    [switch]$DryRun,
    [string]$Repo = "C:\Users\Eren\Desktop\trading-tool",
    [double]$PerCallBudgetUsd,
    [double]$TotalRunBudgetUsd,
    [switch]$ShutdownAfterRun,
    [int]$ShutdownDelaySeconds = 120
)

$ErrorActionPreference = "Stop"

if ($Once -and $DryRun) {
    Write-Error "start.ps1: -Once and -DryRun are mutually exclusive"
    exit 1
}

if ($ShutdownAfterRun -and ($Once -or $DryRun)) {
    Write-Error "start.ps1: -ShutdownAfterRun is incompatible with -Once and -DryRun"
    exit 1
}

if ($ShutdownDelaySeconds -lt 1 -or $ShutdownDelaySeconds -gt 86400) {
    Write-Error "start.ps1: -ShutdownDelaySeconds must be between 1 and 86400 (got $ShutdownDelaySeconds)"
    exit 1
}

function Test-PositiveFiniteDouble {
    # Finite, positive, and > 0 (works on Windows PowerShell 5.1).
    param([double]$Value)
    return (-not [double]::IsNaN($Value)) -and (-not [double]::IsInfinity($Value)) -and ($Value -gt 0)
}

# An unbound [double] parameter is 0.0 (never $null), so "was the parameter
# given?" must come from $PSBoundParameters.
$perCallGiven = $PSBoundParameters.ContainsKey('PerCallBudgetUsd')
$totalGiven = $PSBoundParameters.ContainsKey('TotalRunBudgetUsd')

# Optional caps: omitted parameters fall through to the (nullable) policy
# values in policy.json. Validate only values that were actually given.
if ($perCallGiven -and -not (Test-PositiveFiniteDouble $PerCallBudgetUsd)) {
    Write-Error "start.ps1: -PerCallBudgetUsd must be a finite positive number"
    exit 1
}
if ($totalGiven -and -not (Test-PositiveFiniteDouble $TotalRunBudgetUsd)) {
    Write-Error "start.ps1: -TotalRunBudgetUsd must be a finite positive number"
    exit 1
}
if ($perCallGiven -and $totalGiven -and $PerCallBudgetUsd -gt $TotalRunBudgetUsd) {
    Write-Error "start.ps1: -PerCallBudgetUsd must not exceed -TotalRunBudgetUsd"
    exit 1
}

# Continuous = no -Once and no -DryRun; used only by the shutdown decision.
$isContinuous = -not ($Once -or $DryRun)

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
if ($perCallGiven) { $scriptArgs += "--per-call-budget-usd"; $scriptArgs += "$PerCallBudgetUsd" }
if ($totalGiven) { $scriptArgs += "--total-run-budget-usd"; $scriptArgs += "$TotalRunBudgetUsd" }

Write-Host "start.ps1: running from $repoPath (Once=$Once DryRun=$DryRun PerCallBudgetUsd=$PerCallBudgetUsd TotalRunBudgetUsd=$TotalRunBudgetUsd ShutdownAfterRun=$ShutdownAfterRun)"
Push-Location $repoPath
try {
    & $python @scriptArgs
    $exitCode = $LASTEXITCODE
} finally {
    Pop-Location
}

# Shutdown decision (mirrors shutdown_plan() in orchestrator.py): schedule
# only for a continuous run that ended with a known code 0 or 2; never on
# 130 (Ctrl+C) or 1 (startup/environment failure) or unknown codes.
if ($ShutdownAfterRun -and $isContinuous) {
    if ($exitCode -eq 0 -or $exitCode -eq 2) {
        Write-Host "start.ps1: orchestrator finished (exit code $exitCode); scheduling shutdown in $ShutdownDelaySeconds seconds"
        Write-Host "start.ps1: to cancel the shutdown: shutdown.exe /a"
        & shutdown.exe /s /t $ShutdownDelaySeconds
    } elseif ($exitCode -eq 130) {
        Write-Host "start.ps1: interrupted by Ctrl+C (exit 130); shutdown NOT scheduled"
    } elseif ($exitCode -eq 1) {
        Write-Host "start.ps1: startup/environment failure (exit 1); shutdown NOT scheduled"
    } else {
        Write-Host "start.ps1: unexpected orchestrator exit code $exitCode; shutdown NOT scheduled"
    }
}

Write-Host "start.ps1: orchestrator exited with code $exitCode"
exit $exitCode
