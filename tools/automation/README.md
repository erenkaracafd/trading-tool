# Automation MVP: issue-to-draft-PR orchestrator

Unattended orchestrator for the trading-tool repository. It picks the
lowest-numbered open issue labelled `automation-ready`, runs the repository's
`/work-issue` skill through `claude -p` with a bounded turn budget, then
independently verifies the result and either leaves a draft PR for a human or
merges it — merging only when every gate passes and the policy explicitly
enables it.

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
- **Independent validation.** After `claude` finishes, the orchestrator runs
  its own deterministic checks (branch, clean tree, upstream, draft PR with
  `Closes #<issue>`, reviewer verdict in the PR body, compileall, the full
  pytest suite, `trades.json` SHA-256 vs the protected hash). Every check is
  recorded as evidence. Any failure → `BLOCKED`, never a partial approval.
- **Secrets never touch disk or logs.** Every log line, state payload, and
  report is redacted (`gho_*`, `sk-*`, `Bearer ...`, `key=...`).
- **Ambiguity is never guessed.** A run state (`state/run_state.json`) is
  written atomically after every stage; only unambiguous resumes are allowed.
  Anything else is marked `BLOCKED` for a human.
- **Merge is opt-in.** `auto_merge` defaults to `false`. Merging additionally
  requires a SHA-bound reviewer `APPROVE`, an unchanged head SHA checked
  immediately before merging, and no changes to protected paths
  (`.github/**`, `.claude/**`, `CLAUDE.md`, `ARCHITECTURE.md`,
  `requirements*.txt`, `requirements*.in`, `pyproject.toml`, `Pipfile*`,
  `poetry.lock`, `uv.lock`, `tools/automation/**`).

## Files

| File | Purpose |
|---|---|
| `orchestrator.py` | State machine, adapters, run loop, CLI (`--repo`, `--once`, `--dry-run`) |
| `reviewer.py` | Optional SHA-bound OpenAI review (Responses API) + shared redaction |
| `policy.json` | All tunables (timeouts, turn budget, labels, protected paths, hash) |
| `start.ps1` | Windows launcher resolving `.venv\Scripts\python.exe` |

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
  working directory, so it works correctly from any directory. `gh auth
  status` and `gh api` never carry `--repo`: the pause-label check uses a
  concrete `repos/<owner>/<repo>/labels/<name>` endpoint built from the
  validated slug.
- `claude` CLI on `PATH` with permission to run `/work-issue`.
- Optional: `OPENAI_API_KEY` for the SHA-bound project-manager review. When
  it is unset the reviewer is skipped, `auto_merge` can never merge, and the
  run stops at `READY_FOR_HUMAN`.

## Running it

Foreground (one issue, then exit — good for trying it out):

```powershell
.\tools\automation\start.ps1 -Once
```

Continuous (overnight / unattended; stops at the first `BLOCKED` or
`READY_FOR_HUMAN`, else keeps checking the queue every
`idle_sleep_seconds`):

```powershell
.\tools\automation\start.ps1
```

Read-only plan (no lock, no state, no mutation — prints what a real run
would do):

```powershell
.\tools\automation\start.ps1 -DryRun
```

Directly (without the launcher), from anywhere:

```powershell
C:\Users\Eren\Desktop\trading-tool\.venv\Scripts\python.exe `
  C:\Users\Eren\Desktop\trading-tool\tools\automation\orchestrator.py `
  --repo C:\Users\Eren\Desktop\trading-tool --once
```

### Exit codes

| Code | Meaning |
|---|---|
| 0 | Success (processed and merged; or nothing to do; or prior run already final) |
| 1 | Startup/environment failure (tools missing, auth, dirty tree, lock held, ambiguous state) |
| 2 | Run ended `BLOCKED` — manual inspection required |
| 130 | Interrupted with Ctrl+C (lock released, durable state preserved) |

## Stopping gracefully

- **Ctrl+C** in the foreground session stops the run between steps; the lock
  is released and `run_state.json` is preserved, so a restart resumes where
  possible.
- **Pause without killing:** create `tools\automation\state\PAUSE` (any
  content) or add the repo label `automation-paused`. The loop finishes the
  current issue, then stops picking new work.
- **Hard stop:** delete `tools\automation\state\run.lock` **only after**
  confirming no orchestrator process is running (the lock is a directory; an
  empty one means the last run crashed before cleanup).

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
  `-NoProfile -ExecutionPolicy Bypass -File C:\Users\Eren\Desktop\trading-tool\tools\automation\start.ps1`
- Start: daily at 22:00; "Stop the task if it runs longer than 8 hours".
- Add the `automation-paused` label or create the `PAUSE` file to halt new
  work without stopping the task.

## Policy (`policy.json`)

Defaults (all tunable without code changes):

- `queue_label`: `automation-ready`; `pause_label`: `automation-paused`
- `permission_mode`: `auto`; `max_turns`: 100; `max_budget_usd`: `null`
  (set to a positive finite number to cap claude spend via
  `--max-budget-usd`; `null` = feature off)
- `claude_timeout_seconds`: 3600; `idle_sleep_seconds`: 300
- `max_corrections`: 2 (CHANGES_REQUESTED loops)
- `auto_merge`: `false` — enable only after the draft-PR flow has been
  observed end-to-end with human approval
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
   --output-format stream-json --verbose --max-turns 100` (plus
   `--max-budget-usd <n>` when `max_budget_usd` is set) as an argument array
   — never via a shell; no `--bare`, no `bypassPermissions`. Timeout, non-zero
   exit, or an invalid stream (`--output-format stream-json` must end with a
   successful `result` event: every line parses as JSON, no result event
   reports an error, the last result event has `subtype: "success"`) →
   `BLOCKED`.
6. Independent validation (11 checks, each recorded as evidence) → any
   failure `BLOCKED`.
7. Optional SHA-bound reviewer (`OPENAI_API_KEY`): the reviewer must echo
   the exact head SHA; a mismatch, malformed/refused/truncated response, or
   timeout is `BLOCKED`, never approval.
8. `CHANGES_REQUESTED` → correction loop (≤ `max_corrections` rounds; each
   round re-runs all validation plus a new SHA-bound review; no progress →
   `BLOCKED`).
9. Merge gate: protected paths → `auto_merge` → SHA-bound `APPROVE` → fresh
   head-SHA check → `gh pr ready <n>` (draft PRs cannot merge) → re-fetch and
   revalidate (state `OPEN`, head SHA == reviewed SHA, headRefName == current
   branch) → `gh pr merge <n> --merge --match-head-commit <reviewed_sha>`
   (never squash or rebase; the CLI flag binds the merge to the reviewed head
   commit) → verify GitHub reports `MERGED` → `git switch main` +
   `git pull --ff-only`. Any gate not passed stops at `READY_FOR_HUMAN` with
   a local report; any failure inside the ready/revalidate/merge steps is
   `BLOCKED`.
