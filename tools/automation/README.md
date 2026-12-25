# Automation V2.2: Pro-only unattended `/work-issue` queue (optional estimated-USD caps)

> **Not in use since 2026-12-20.** Kept for reference. Current work follows
> [ARCHITECTURE.md §34](../../ARCHITECTURE.md#34-development-workflow).

Unattended orchestrator for the trading-tool repository. It picks the
lowest-numbered open issue labelled `automation-ready`, re-validates that
exact state immediately before invoking, runs the repository's
`/work-issue` skill through `claude -p` with a bounded turn budget, then
independently verifies the result and either leaves a draft PR for a human or
merges it. The overnight run is bounded (three successfully merged issues by
default, a hard wall-clock timeout per Claude call, and a maximum turn count),
Pro-only (the user has explicitly prohibited `deepseek-v4-flash`), and exits
when the prepared queue is empty. Estimated-USD caps (`max_budget_usd` /
`total_run_budget_usd`) are **optional**: `null` in `policy.json` means
"unlimited by the orchestrator", and no `--max-budget-usd` is passed to
Claude when no effective cap exists.

**"Unlimited by the orchestrator" is not unlimited execution.** The wall-clock
timeout (`claude_timeout_seconds`), the per-call turn limit (`max_turns`), the
per-run issue limit (`max_issues_per_run`), the provider's API balance, pause
controls, and the reviewer/deterministic merge gates all remain active.

**This is paper-trading infrastructure. It never trades, never moves money,
and never bypasses deterministic risk, accounting, persistence, or execution
controls.** It exists to turn queued issues into reviewable draft PRs while a
human is offline.

## Design principles (fail closed)

- **Single worker.** A lock directory (`state/run.lock`, created with an
  exclusive `mkdir`) guarantees that only one automation run is active.
- **Read-only until it must act.** The run refuses to start unless the
  working tree is clean, `git`, `gh`, and `claude` are on `PATH`, `gh` is
  authenticated, and the checkout matches the expected repository.
- **Pro-only model pin.** Every `claude -p` invocation (initial and
  corrections) passes `--model <primary_model>` and a dedicated child
  environment that overrides every model-selection variable
  (`ANTHROPIC_MODEL`, the three `ANTHROPIC_DEFAULT_*_MODEL` variables,
  `ANTHROPIC_SMALL_FAST_MODEL`, `CLAUDE_CODE_SUBAGENT_MODEL`) to the policy's
  primary/auxiliary models. No fallback model is configured and the parent
  environment is never mutated. The terminal result's model-usage evidence is
  **required and fail-closed**: the exact installed Claude Code 2.1.227 result
  schema carries `modelUsage`, so evidence is available; any used model
  containing the forbidden substring (`flash`, case-insensitive) → `BLOCKED`,
  and missing/empty/malformed evidence → `BLOCKED`. Pro-only execution is
  never silently claimed without evidence.
- **Optional estimated-USD caps.** `max_budget_usd` (per-call cap) and
  `total_run_budget_usd` (cumulative cap) may each be a positive finite
  number or `null` (unlimited by the orchestrator), independently. A
  per-call-only cap is passed as `--max-budget-usd <cap>`; a total-run-only
  cap clamps every call to the remaining total; with neither cap no
  `--max-budget-usd` flag is passed at all. Supplied caps are validated
  (finite, positive, per-call ≤ total-run when both are set). Claude's
  reported `total_cost_usd` is always parsed, validated, accumulated, and
  reported as telemetry (list-price estimation, **not** provider invoice
  certainty) even when no caps are configured; a malformed, non-finite, or
  negative reported cost is still `BLOCKED`. When a total-run cap exists,
  exhausting it stops the run cleanly before the next issue; provider balance
  exhaustion remains an ordinary Claude/API failure that blocks safely.
- **Stale-queue race protection.** Immediately before invoking Claude, the
  orchestrator re-fetches the selected issue's exact state with a
  repo-anchored `gh issue view <n> --json state,labels`. If the issue is no
  longer `OPEN` or no longer carries the queue label it is skipped **without
  BLOCKED** and excluded from this run's selection (the run reselects the
  next eligible issue, still lowest-numbered first). A malformed or ambiguous
  response is fail-closed (`BLOCKED`), never guessed. No sleeps or
  eventual-consistency polling are involved.
- **Background-agent waits cannot extend the wall clock.** Every owned
  `claude -p` child (initial and correction invocations) receives
  `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0`, so a Claude background subagent
  wait can never stretch the run past the orchestrator's authoritative
  `claude_timeout_seconds`. The parent process environment is never mutated.
- **Independent validation.** After `claude` finishes, the orchestrator runs
  its own deterministic checks (branch, clean tree, upstream, exactly one
  draft PR with `Closes #<issue>`, reviewer verdict in the PR body,
  compileall, the full pytest suite, `trades.json` SHA-256 vs the protected
  hash). Every check is recorded as evidence. Any failure → `BLOCKED`, never
  a partial approval.
- **Every terminal outcome is reported.** Each terminal outcome — `MERGED`,
  `READY_FOR_HUMAN`, `BLOCKED`, and a clean no-work completion — writes a
  fresh redacted `report-<run_id>-<nn>.md` under `state/logs/` (unique
  suffix per run, so a prior report is never overwritten or misidentified).
  A `BLOCKED` report carries the run id, the selected issue (when any), the
  stage, the exact redacted block reason, the validation evidence, Claude
  session/exit/turn/cost telemetry when available, and branch/PR/SHA when
  available, plus human recovery guidance. A report-write failure is logged
  and never hides the original block reason or terminal outcome.
- **Secrets never touch disk or logs.** Every log line, state payload, and
  report is redacted (`gho_*`, `sk-*`, `Bearer ...`, `key=...`). Environment
  values are never logged; only the configured model names may appear.
- **Ambiguity is never guessed.** A run state (`state/run_state.json`) is
  written atomically after every stage; only unambiguous resumes are allowed.
  Anything else is marked `BLOCKED` for a human.
- **Merge stays gated.** `auto_merge` is enabled for the prepared unattended
  queue, but merging still requires the built-in `trading-reviewer` to record
  an unambiguous `APPROVE`, all deterministic checks, an unchanged head SHA
  immediately before merging, and no changes to protected paths
  (`.github/**`, `.claude/**`, `CLAUDE.md`, `ARCHITECTURE.md`,
  `requirements*.txt`, `requirements*.in`, `pyproject.toml`, `Pipfile*`,
  `poetry.lock`, `uv.lock`, `tools/automation/**`).

## Files

| File | Purpose |
|---|---|
| `orchestrator.py` | State machine, adapters, run loop, stale-queue revalidation, terminal reports, CLI (`--repo`, `--once`, `--dry-run`, optional `--per-call-budget-usd`, `--total-run-budget-usd`), pure `shutdown_plan` helper |
| `reviewer.py` | Optional SHA-bound OpenAI review (Responses API) + shared redaction |
| `policy.json` | All tunables (models, forbidden substring, nullable budgets, timeouts, labels, protected paths, hash) |
| `start.ps1` | Windows launcher resolving `.venv\Scripts\python.exe`; optional budget params; optional delayed shutdown |

## Requirements

- Windows (launcher) with the repository's `.venv` created
  (`python -m venv .venv` + dependencies installed — nothing extra is
  needed by the automation itself, standard library only).
- `gh` CLI authenticated: `gh auth login` (or a `GH_TOKEN`/`GITHUB_TOKEN`
  environment variable that `gh` picks up). The orchestrator resolves the
  repository slug once at startup (`gh repo view --json nameWithOwner`,
  validated as a strict `owner/repo` form) and anchors every subsequent gh
  command with `--repo <slug>` appended at the end of the argv
  (`gh pr list ... --repo owner/repo`), running with the repository root as
  working directory, so it works correctly from any directory. The remote
  pause check is an anchored `gh issue list` for an open issue carrying the
  configured pause label. The stale-queue revalidation is the anchored
  `gh issue view <n> --json state,labels`.
- `claude` CLI on `PATH` with permission to run `/work-issue`. The Pro-only
  pin requires the installed result schema to carry model-usage evidence
  (`modelUsage`; the exact installed Claude Code 2.1.227 schema does) so the
  orchestrator can fail closed against `deepseek-v4-flash`.
- Optional: `OPENAI_API_KEY` adds a SHA-bound project-manager review. It is an
  extra gate when configured, not a requirement for unattended merging; the
  built-in `trading-reviewer` verdict remains mandatory either way.

## Running it

Foreground (one issue, then exit — good for trying it out):

```powershell
.\tools\automation\start.ps1 -Once
```

Continuous run (stops at the first `BLOCKED` or `READY_FOR_HUMAN`, after
`max_issues_per_run` successful merges, or when the queue is empty). No
budget arguments are required — the checked-in policy defaults (`null` =
unlimited by the orchestrator) apply when they are omitted:

```powershell
.\tools\automation\start.ps1
```

The same run with explicit estimated-USD caps (each optional on its own;
omitted parameters fall through to the nullable policy values and are never
turned into CLI arguments):

```powershell
.\tools\automation\start.ps1 -PerCallBudgetUsd 10 -TotalRunBudgetUsd 40
```

The same run with an optional delayed Windows shutdown (scheduled only after
the orchestrator exits with code 0 or 2; never on 130/1):

```powershell
.\tools\automation\start.ps1 -PerCallBudgetUsd 10 -TotalRunBudgetUsd 40 `
  -ShutdownAfterRun -ShutdownDelaySeconds 120
```

Read-only plan (no lock, no state, no mutation — prints what a real run
would do; needs no budgets):

```powershell
.\tools\automation\start.ps1 -DryRun
```

Directly (without the launcher), from anywhere:

```powershell
C:\Users\Eren\Desktop\trading-tool\.venv\Scripts\python.exe `
  C:\Users\Eren\Desktop\trading-tool\tools\automation\orchestrator.py `
  --repo C:\Users\Eren\Desktop\trading-tool --once
```

`--per-call-budget-usd` / `--total-run-budget-usd` override the policy values
for the run; omitted CLI arguments inherit the policy values, and `null`
policy values mean unlimited by the orchestrator. Any supplied value must be
finite and positive, and the per-call cap must not exceed the total-run cap
(exit 1 otherwise). `--dry-run` works without budget arguments.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | Success (processed and merged; or nothing to do; or prior run already final) |
| 1 | Startup/environment failure (tools missing, auth, dirty tree, lock held, ambiguous state, invalid supplied budget) |
| 2 | Run ended `BLOCKED` — manual inspection required |
| 130 | Interrupted with Ctrl+C (lock released, durable state preserved) |

## Terminal reports

Every terminal outcome writes a fresh redacted `state/logs/report-<run_id>-<nn>.md`
(unique `-<nn>` suffix computed from existing files for that run id, so a
prior report is never overwritten or misidentified):

- `MERGED`: issue, branch, PR, head SHA, validation evidence, Claude
  telemetry, merge outcome.
- `READY_FOR_HUMAN`: the same plus the merge-gate reason and human next steps.
- `BLOCKED`: run id, selected issue (when any), stage, the exact redacted
  block reason, validation evidence, Claude session/exit/turn/cost telemetry
  when available, branch/PR/SHA when available, and recovery guidance
  (inspect logs, fix the cause, clear `run_state.json`; never stash, reset,
  clean, overwrite, or force-push).
- Clean no-work completion (empty queue, pause, budget-exhausted stop):
  a report is still written so the run leaves a durable trace.

All USD figures in reports are the Claude-reported telemetry (list-price
estimation), not provider invoice certainty.

## Stopping gracefully

- **Ctrl+C** terminates the active Claude child (with a bounded kill fallback),
  releases the lock, and preserves `run_state.json`; it does not leave an
  orphan `claude.exe` from the automation run. Exit code 130 is returned, and
  `-ShutdownAfterRun` never schedules a shutdown after Ctrl+C.
- **Pause new work:** create `tools\automation\state\PAUSE` (any content), or
  create/open a GitHub issue carrying the `automation-paused` label. Merely
  creating the label does not pause anything. The loop checks pause only
  between issues and then exits cleanly.
- **Hard stop:** delete `tools\automation\state\run.lock` **only after**
  confirming no orchestrator process is running (the lock is a directory; an
  empty one means the last run crashed before cleanup).

## Optional delayed Windows shutdown

`start.ps1 -ShutdownAfterRun -ShutdownDelaySeconds <1..86400>` (default delay
120 s) lets an unattended continuous run shut the machine down after the
orchestrator has exited. Rules (mirrored by the pure `shutdown_plan` helper in
`orchestrator.py`, exercised offline by the test suite):

- Opt-in only; never enabled by default.
- Incompatible with `-Once` and `-DryRun` (rejected with exit 1).
- Scheduled **only after** the orchestrator process has exited with a known
  code: exit **0** (normal completion, queue exhaustion, `READY_FOR_HUMAN`)
  or exit **2** (runtime `BLOCKED`) may schedule. Exit **130** (Ctrl+C) and
  exit **1** (startup/environment failure before a real run) never schedule.
- The exact reason, the delay, and the recovery command `shutdown.exe /a`
  are printed before scheduling via `shutdown.exe /s /t <delay>`; the
  original orchestrator exit code is preserved and returned.

## Recovery after interruption

`state/run_state.json` records the stage at every step (written atomically).
On restart:

- Pre-issue stages (`idle`, `starting`, `selecting`, `paused`) resume
  cleanly.
- `READY_FOR_HUMAN` / `MERGED` resumes only when GitHub reports the recorded
  PR as merged — then a fresh run starts.
- `BLOCKED` and every in-issue stage require a human: read the logs under
  `state/logs/` (timestamped `run-*.log` plus a `report-*.md` for **every**
  terminal outcome), fix the cause, and clear `run_state.json` to restart.

## Windows Task Scheduler (overnight example)

- Program: `powershell.exe`
- Arguments:
  `-NoProfile -ExecutionPolicy Bypass -File C:\Users\Eren\Desktop\trading-tool\tools\automation\start.ps1`
  (add `-PerCallBudgetUsd 10 -TotalRunBudgetUsd 40` only if you want the
  estimated-USD caps; without them the nullable policy defaults apply)
- To shut the machine down after the run (opt-in; the task's machine must be
  allowed to shut down): append
  `-ShutdownAfterRun -ShutdownDelaySeconds 120` to the Arguments. Shutdown is
  scheduled only when the orchestrator exits with code 0 or 2; a Ctrl+C
  (130) or startup failure (1) never schedules it. The recovery command
  `shutdown.exe /a` is printed before scheduling.
- Start: daily at 22:00; "Stop the task if it runs longer than 8 hours".
- Open an issue carrying the `automation-paused` label, or create the local
  `PAUSE` file, to halt new work without stopping the task.

## Policy (`policy.json`)

Defaults (all tunable without code changes):

- `queue_label`: `automation-ready`; `pause_label`: `automation-paused`
- `permission_mode`: `auto`; `max_turns`: 100
- **Models (Pro-only pin):** `primary_model`: `deepseek-v4-pro[1m]`;
  `auxiliary_model`: `deepseek-v4-pro`; `forbidden_model_substring`: `flash`.
  Both models must be non-empty and must not contain the forbidden substring
  (case-insensitive) — a `flash`-containing configuration is rejected at load.
  Every `claude -p` invocation passes `--model <primary_model>` plus the six
  environment overrides (`ANTHROPIC_MODEL`, `ANTHROPIC_DEFAULT_OPUS_MODEL`,
  `ANTHROPIC_DEFAULT_SONNET_MODEL`, `ANTHROPIC_DEFAULT_HAIKU_MODEL`,
  `ANTHROPIC_SMALL_FAST_MODEL`, `CLAUDE_CODE_SUBAGENT_MODEL` → auxiliary)
  plus `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0` (no Claude background-agent
  wait ceiling in print mode; the orchestrator's `claude_timeout_seconds`
  stays the authoritative wall clock). No fallback model is configured. The
  successful final result event must carry a non-empty `modelUsage` (or
  `model_usage`) object; any used model ID or canonical model containing the
  forbidden substring — and any missing/empty/malformed evidence — is
  `BLOCKED` and never merged.
- **Estimated-USD caps (optional; each independently `null` = unlimited by
  the orchestrator):** the checked-in defaults are `max_budget_usd`: `null`
  and `total_run_budget_usd`: `null`. Any non-null value must be finite and
  positive, and `max_budget_usd <= total_run_budget_usd` when both are set.
  With no effective per-call cap no `--max-budget-usd` is passed; a
  total-run-only cap clamps every call to the remaining total. Claude's
  reported `total_cost_usd` is validated (malformed/non-finite/negative →
  `BLOCKED`), accumulated into durable cumulative spend in
  `state/run_state.json`, and included in heartbeats and reports as
  telemetry (list-price estimation, not provider invoice certainty) even
  when no caps exist. With a total-run cap, exhaustion stops the run cleanly
  (exit 0) before the next issue. Provider balance exhaustion is an ordinary
  Claude/API failure and blocks safely.
- `claude_timeout_seconds`: 3600 (authoritative hard wall-clock bound per
  Claude call); `claude_heartbeat_seconds`: 30 (prints a visible liveness
  line, including cumulative spend, while Claude works);
  `idle_sleep_seconds`: 300
- `max_corrections`: 2 (CHANGES_REQUESTED loops)
- `max_issues_per_run`: 3; `stop_when_queue_empty`: `true`
- `auto_merge`: `true` — still fail-closed behind protected-path, reviewer,
  tests, hash, PR identity, and head-SHA gates
- `python_executable`: `.venv/Scripts/python.exe` (relative to the repo root)
- `protected_paths`: the 11 patterns above
- `protected_trades_hash`: SHA-256 of `trades.json`; any change to the file
  fails the validation gate and blocks

## What the run does, step by step

1. Environment checks (tools, `gh auth status`, checkout, clean tree).
2. Lock `state/run.lock`; load or resume `run_state.json`.
3. Select the lowest-numbered open issue labelled `automation-ready`
   (skips when paused). Issues merged or revalidated as ineligible during
   this run are never re-selected, so a stale queue-list response cannot
   re-select them.
4. `git switch main` + `git pull --ff-only origin main` (fail closed on
   divergence).
5. Immediately before invoking, re-fetch the selected issue's exact state
   (`gh issue view <n> --json state,labels`): no longer `OPEN` or no longer
   carrying the queue label → skip without BLOCKED and reselect the next
   eligible issue; a failed call or malformed/ambiguous response → `BLOCKED`.
6. `claude -p "Run the /work-issue skill for issue N" --permission-mode auto
   --output-format stream-json --verbose --max-turns 100 --model
   deepseek-v4-pro[1m]` (plus `--max-budget-usd <cap>` only when an effective
   cap exists) as an argument array — never via a shell; no `--bare`, no
   `bypassPermissions`. The `--model` flag is always present (Pro-only pin).
   The child environment overrides all six model-selection variables and
   sets `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0`; the parent environment is
   never mutated. Timeout, non-zero exit, or an invalid stream
   (`--output-format stream-json` must end with a successful `result` event:
   every line parses as JSON, no result event reports an error, the last
   result event has `subtype: "success"`) → `BLOCKED`. The successful result
   must carry non-empty model-usage evidence proving Pro-only execution (a
   `flash`-containing model ID or canonical model, or missing/malformed
   evidence → `BLOCKED`). Claude's reported `total_cost_usd` is validated
   (malformed/non-finite/negative → `BLOCKED`) and accumulated into durable
   cumulative spend before the next step; with a total-run cap exhausted the
   run stops cleanly (exit 0) before selecting or invoking another issue.
7. Independent validation (11 checks, each recorded as evidence) → any
   failure `BLOCKED`.
8. Require one unambiguous built-in `trading-reviewer: APPROVE` (accepting
   the real `/work-issue` PR wording as well as `verdict: APPROVE`; rejecting
   negative, conflicting, and ambiguous wording). Optional SHA-bound reviewer
   (`OPENAI_API_KEY`): when configured, it must echo
   the exact head SHA; a mismatch, malformed/refused/truncated response, or
   timeout is `BLOCKED`, never approval.
9. `CHANGES_REQUESTED` → correction loop (≤ `max_corrections` rounds; each
   round re-runs all validation plus a new SHA-bound review; no progress →
   `BLOCKED`). Every correction invocation gets the same environment (model
   pin plus `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0`) and the same cap rules.
10. Merge gate: protected paths → `auto_merge` → built-in `trading-reviewer`
    `APPROVE` → optional SHA-bound `APPROVE` when configured → fresh
    head-SHA check → `gh pr ready <n>` (draft PRs cannot merge) → re-fetch and
    revalidate (state `OPEN`, head SHA == reviewed SHA, headRefName == current
    branch) → `gh pr merge <n> --merge --match-head-commit <reviewed_sha>`
    (never squash or rebase; the CLI flag binds the merge to the reviewed head
    commit) → verify GitHub reports `MERGED` → `git switch main` +
    `git pull --ff-only`. Any gate not passed stops at `READY_FOR_HUMAN` with
    a fresh report; any failure inside the ready/revalidate/merge steps is
    `BLOCKED`.
11. Every terminal outcome writes a fresh redacted
    `state/logs/report-<run_id>-<nn>.md` (unique naming; never overwrites a
    prior report). A progress-only run that produced no commit or PR still
    `BLOCKED`s — exit code 0 alone is never completion.

After a successful merge, the loop pulls `main` and selects the next prepared
`automation-ready` issue. It never invents work: an empty queue exits, and the
per-run merge limit prevents an unbounded overnight session.
