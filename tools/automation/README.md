# Automation V2.1: bounded, Pro-only, budgeted unattended `/work-issue` queue

Unattended orchestrator for the trading-tool repository. It picks the
lowest-numbered open issue labelled `automation-ready`, runs the repository's
`/work-issue` skill through `claude -p` with a bounded turn budget, then
independently verifies the result and either leaves a draft PR for a human or
merges it. The overnight run is bounded (three successfully merged issues by
default), Pro-only (the user has explicitly prohibited `deepseek-v4-flash`),
explicitly budgeted (per-call and total-run USD caps), and exits when the
prepared queue is empty.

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
- **Bounded spend.** A positive finite per-call budget and a positive finite
  total-run budget are mandatory (no unlimited unattended runs). `--max-budget-usd`
  is always passed, clamped to the remaining total-run budget; cumulative spend
  is persisted in `run_state.json` and stops the run cleanly before a new issue
  when exhausted. Claude's reported `total_cost_usd` is the automation's
  enforcement/accounting signal — **not** provider invoice certainty.
- **Independent validation.** After `claude` finishes, the orchestrator runs
  its own deterministic checks (branch, clean tree, upstream, draft PR with
  `Closes #<issue>`, reviewer verdict in the PR body, compileall, the full
  pytest suite, `trades.json` SHA-256 vs the protected hash). Every check is
  recorded as evidence. Any failure → `BLOCKED`, never a partial approval.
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
| `orchestrator.py` | State machine, adapters, run loop, CLI (`--repo`, `--once`, `--dry-run`, `--per-call-budget-usd`, `--total-run-budget-usd`), pure `shutdown_plan` helper |
| `reviewer.py` | Optional SHA-bound OpenAI review (Responses API) + shared redaction |
| `policy.json` | All tunables (models, forbidden substring, budgets, timeouts, labels, protected paths, hash) |
| `start.ps1` | Windows launcher resolving `.venv\Scripts\python.exe`; budget params; optional delayed shutdown |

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
  configured pause label.
- `claude` CLI on `PATH` with permission to run `/work-issue`. The Pro-only
  pin requires the installed result schema to carry model-usage evidence
  (`modelUsage`; the exact installed Claude Code 2.1.227 schema does) so the
  orchestrator can fail closed against `deepseek-v4-flash`.
- Optional: `OPENAI_API_KEY` adds a SHA-bound project-manager review. It is an
  extra gate when configured, not a requirement for unattended merging; the
  built-in `trading-reviewer` verdict remains mandatory either way.

## Running it

Foreground (one issue, then exit — good for trying it out; per-call budget
from the parameter or the checked-in non-null policy value):

```powershell
.\tools\automation\start.ps1 -Once
```

Bounded overnight run (stops at the first `BLOCKED` or `READY_FOR_HUMAN`,
after `max_issues_per_run` successful merges, when the total-run budget is
exhausted, or when the queue is empty). A real continuous run **must** pass
both budgets explicitly:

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
  --repo C:\Users\Eren\Desktop\trading-tool --once `
  --per-call-budget-usd 10 --total-run-budget-usd 40
```

`--per-call-budget-usd` / `--total-run-budget-usd` override the policy values
for the run; a real (non-dry) run refuses to start when the effective budgets
are missing, non-finite, non-positive, or when the per-call budget exceeds the
total-run budget (exit 1). `--dry-run` works without budget arguments.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | Success (processed and merged; or nothing to do; or prior run already final) |
| 1 | Startup/environment failure (tools missing, auth, dirty tree, lock held, ambiguous state) |
| 2 | Run ended `BLOCKED` — manual inspection required |
| 130 | Interrupted with Ctrl+C (lock released, durable state preserved) |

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
  `state/logs/` (timestamped `run-*.log` plus a `report-*.md` for
  READY_FOR_HUMAN), fix the cause, and clear `run_state.json` to restart.

## Windows Task Scheduler (overnight example)

- Program: `powershell.exe`
- Arguments:
  `-NoProfile -ExecutionPolicy Bypass -File C:\Users\Eren\Desktop\trading-tool\tools\automation\start.ps1 -PerCallBudgetUsd 10 -TotalRunBudgetUsd 40`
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
  `ANTHROPIC_SMALL_FAST_MODEL`, `CLAUDE_CODE_SUBAGENT_MODEL` → auxiliary);
  no fallback model is configured. The successful final result event must
  carry a non-empty `modelUsage` (or `model_usage`) object; any used model ID
  or canonical model containing the forbidden substring — and any
  missing/empty/malformed evidence — is `BLOCKED` and never merged.
- **Budgets (required, positive, finite):** `max_budget_usd`: `10.0`
  (per-Claude-call cap via `--max-budget-usd`, always passed, clamped to the
  remaining total-run budget) and `total_run_budget_usd`: `40.0` (the prior
  run spent ~$9.10 on one issue; three issues plus correction rounds are
  explicitly bounded). Validation requires `max_budget_usd <=
  total_run_budget_usd`; `null` is no longer accepted. Cumulative spend from
  every Claude invocation (initial, corrections, and failed terminal results
  with recoverable usage) is persisted in `state/run_state.json`
  (`total_cost_usd`), included in heartbeats/reports, and stops the run
  cleanly (exit 0) before a new issue when exhausted. A malformed,
  non-finite, or negative reported cost is `BLOCKED`; a merely absent cost
  counts as $0.00 (logged as unknown). Claude's reported `total_cost_usd` is
  the automation's enforcement/accounting signal, not provider invoice
  certainty.
- `claude_timeout_seconds`: 3600; `claude_heartbeat_seconds`: 30 (prints a
  visible liveness line, including cumulative spend, while Claude works);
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
   (skips when paused).
4. `git switch main` + `git pull --ff-only origin main` (fail closed on
   divergence).
5. `claude -p "Run the /work-issue skill for issue N" --permission-mode auto
   --output-format stream-json --verbose --max-turns 100 --model
   deepseek-v4-pro[1m] --max-budget-usd <cap>` as an argument array — never
   via a shell; no `--bare`, no `bypassPermissions`. The `--model` flag is
   always present (Pro-only pin) and `--max-budget-usd` is always present
   (`cap` = min(per-call budget, remaining total-run budget); never
   unlimited). The child environment overrides all six model-selection
   variables; the parent environment is never mutated. Timeout, non-zero exit,
   or an invalid stream (`--output-format stream-json` must end with a
   successful `result` event: every line parses as JSON, no result event
   reports an error, the last result event has `subtype: "success"`) →
   `BLOCKED`. The successful result must carry non-empty model-usage evidence
   proving Pro-only execution (a `flash`-containing model ID or canonical
   model, or missing/malformed evidence → `BLOCKED`). Claude's reported
   `total_cost_usd` is validated (malformed/non-finite/negative →
   `BLOCKED`) and accumulated into durable cumulative spend before the next
   step; with no positive total-run budget left the run stops cleanly (exit
   0) before selecting or invoking another issue.
6. Independent validation (11 checks, each recorded as evidence) → any
   failure `BLOCKED`.
7. Require one unambiguous built-in `trading-reviewer: APPROVE` (accepting
   the real `/work-issue` PR wording as well as `verdict: APPROVE`; rejecting
   negative, conflicting, and ambiguous wording). Optional SHA-bound reviewer
   (`OPENAI_API_KEY`): when configured, it must echo
   the exact head SHA; a mismatch, malformed/refused/truncated response, or
   timeout is `BLOCKED`, never approval.
8. `CHANGES_REQUESTED` → correction loop (≤ `max_corrections` rounds; each
   round re-runs all validation plus a new SHA-bound review; no progress →
   `BLOCKED`).
9. Merge gate: protected paths → `auto_merge` → built-in `trading-reviewer`
   `APPROVE` → optional SHA-bound `APPROVE` when configured → fresh
   head-SHA check → `gh pr ready <n>` (draft PRs cannot merge) → re-fetch and
   revalidate (state `OPEN`, head SHA == reviewed SHA, headRefName == current
   branch) → `gh pr merge <n> --merge --match-head-commit <reviewed_sha>`
   (never squash or rebase; the CLI flag binds the merge to the reviewed head
   commit) → verify GitHub reports `MERGED` → `git switch main` +
   `git pull --ff-only`. Any gate not passed stops at `READY_FOR_HUMAN` with
   a local report; any failure inside the ready/revalidate/merge steps is
   `BLOCKED`.

After a successful merge, the loop pulls `main` and selects the next prepared
`automation-ready` issue. It never invents work: an empty queue exits, and the
per-run merge limit prevents an unbounded overnight session.
