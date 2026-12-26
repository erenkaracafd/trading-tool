# Claude Code Project Instructions

Python paper-trading analysis and decision tool: crypto from Binance public data (ccxt), daily equities (XIST/BIST, XNAS, XNYS) from Twelve Data, plus an optional Yahoo Finance adapter for XIST. No real orders are ever placed. Only the crypto 1H strategy opens paper positions; daily and equity scans are analysis-only. Direction: provider-agnostic, multi-market analysis and decision platform.

## How work is organized

- Planning and coding happen in separate chats. The planning chat turns approved decisions into GitHub issues (goal, exact scope, allowed files, acceptance criteria, validation). An implementation chat running Claude Sonnet delivers one issue at a time through `/work-issue <N>` and stops at a draft PR.
- `DEVELOPMENT_PLAN.md` holds the order of work (milestones M0 to M10), the maintainer's decisions (DEC-1 and following) and the issue list. Its section 5 has extra rules for the implementation chat: read that section, not the whole plan.
- Financial design decisions (strategy rules, parameters, risk limits, markets, timeframes) come from the maintainer. Never invent or change them; if an issue leaves one open, stop and ask.
- The maintainer decides what gets merged.
- "Phase 1" in code comments, dashboard labels and PR #150 means Financial Phase 1 (the crypto 1H strategy), not roadmap Phase 1 (modularization).

## Tech stack

- Python 3 in the project-local `.venv` (currently 3.13). No build or packaging step: no `pyproject.toml`, `setup.py` or pytest config.
- `requirements.txt` (pinned runtime packages): numpy, pandas, ccxt (core); requests (sentiment, Twelve Data); streamlit, plotly (dashboard only).
- `requirements-dev.txt`: pinned pytest, pytest-cov. `requirements-yahoo.txt`: pinned yfinance (optional, imported lazily).

## Layout

- `app.py`: single entry point; CLI under `python`, web dashboard under `streamlit run`.
- `trade_tool/`: the package.
  - `cli.py`, `streamlit_app.py`: terminal mode (flags, unattended loop) and the dashboard.
  - `config.py`: strategy defaults, crypto watchlist, timeframes, `trades.json` path.
  - `indicators.py`, `signals.py`: the crypto 1H trend-breakout strategy with its BTC regime, and the RSI/MACD/SMA200 signals of the daily scans; decided on closed candles only.
  - `scanner.py`, `pipeline.py`: candidate ranking and the scan → signal → decision → paper-trade flow.
  - `sentiment.py`: Fear & Greed + headline keywords; recorded by default, vetoes entries only when turned on.
  - `risk/`: deterministic risk engine (ATR sizing, portfolio caps, precision; ALLOW/REDUCE/BLOCK).
  - `decision/`: deterministic decision engine, its models, append-only JSONL audit.
  - `execution.py`, `stops.py`, `models.py`, `locking.py`: paper executor, PnL/stop math, records, file locks.
  - `market_data/`: provider contract, routing service, composition (`bootstrap.py`), validation, freshness, sessions; adapters in `providers/`; two live smoke-test modules.
  - `instruments.py`, `watchlists.py`: canonical instrument IDs (e.g. `EQUITY:XIST:THYAO`) and saved watchlists.
  - `reporting.py`, `display.py`: end-of-day report/export, Phase 1 scorecard and console output.
  - `ai/`: Phase 3A offline foundation (schemas, provider contract, mock); not imported by the app.
- `tests/`: flat pytest suite with `conftest.py`.
- `docs/`: Gate A live-validation guide and evidence.
- `.claude/`: implementer/reviewer agents and the `/work-issue` skill.
- `.agents/`, `.codex/`, `tools/automation/`: Codex skills/agents and the old orchestrator; that automation is no longer used.

## Commands (PowerShell, repo root; POSIX venv: `.venv/bin/python`)

- Setup: `py -3.13 -m venv .venv`, then `.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-dev.txt -r requirements-yahoo.txt`.
- Dashboard: `.venv\Scripts\python.exe -m streamlit run app.py`.
- CLI one-shot scan: `.venv\Scripts\python.exe app.py`. Flags include `--loop` (poll every 60 s), `--report`, `--risk-status`, `--no-sentiment`, `--symbols`, `--timeframe`, `--risk-*`, `--equity-*`, `--unified-daily-scan`; see `--help`.
- `app.py --reset` wipes the paper portfolio and trade history in `trades.json` (destructive). It copies the ledger to `trades.<UTC time>.archive.json` first.
- Candle history for the replay (network, public Binance data): `.venv\Scripts\python.exe -m trade_tool.market_data.history --from 2020-10-01 --timeframe 1h` (or `4h`). Writes `storage/history/` (gitignored) under the current directory; a later run adds only missing candles.
- Replay report (offline, reads `storage/history/`): `.venv\Scripts\python.exe -m trade_tool.replay --from 2021-01-01 --to 2024-12-31`. Prints a summary and writes Markdown and JSON to `storage/replay/` (gitignored). `--evidence` runs both periods of DEC-1 and is for the official run of M1-8 (#162): the period from 2025 on is used once. `--round-1` runs V1 to V4 of DEC-1 and, at most once, the best of them on the period from 2025 on; it needs the 1H and the 4H history and is for the official run of round 1 (M2-2): no version runs on real candles before it. `--round-2` runs V5 and V6 (V4 with limit orders for the entry) on 2021 to 2024 and then, at most once, each that meets all limits there on the period from 2025 on; it needs the 4H history and the minutes below and is for the official run of round 2 (M2-3): V5 and V6 do not run on real candles before it.
- Minutes after each signal, for round 2 (network, public Binance data): `.venv\Scripts\python.exe -m trade_tool.replay.entry_minutes`. Reads the stored 4H history and writes `storage/history/entry_minutes_15m.csv`; a later run adds only the missing windows.
- Tests: `.venv\Scripts\python.exe -m pytest -q` (full suite); focused: append `tests/<file>.py`.
- GitHub runs the full suite on every pull request to `main` and every push to `main` (`.github/workflows/tests.yml`). Which runs count as evidence: the testing policy in `AGENTS.md`.
- Live smoke tests (network), run with the venv Python: `-m trade_tool.market_data.smoke_test_yahoo_finance` (keyless), `-m trade_tool.market_data.smoke_test_twelve_data` (needs `TWELVE_DATA_API_KEY`).
- No build step. Always use the `.venv` interpreter. A git worktree without its own `.venv` uses the one of the main checkout, called from the worktree's root: `& "$(Split-Path (git rev-parse --path-format=absolute --git-common-dir))\.venv\Scripts\python.exe" -m pytest -q`.

## Secrets and environment

- `TWELVE_DATA_API_KEY`: needed for the app's equity features; Yahoo is selected only explicitly (by its smoke test). `CRYPTOPANIC_API_TOKEN`: optional news headlines.
- `TRADE_TOOL_STATE_DIR` (optional, not a secret): the folder of a paper run, where the CLI and the dashboard keep `trades.json`, its lock file and `decision_audit.jsonl`. The folder has to exist, the app does not create it; not set or empty, these stay where they were before.
- Code reads process environment variables only; nothing loads `.env`. Never commit secrets (`.env`, `.streamlit/secrets.toml` are gitignored).

## Critical files

- `ARCHITECTURE.md`: architectural contract and roadmap.
- `DEVELOPMENT_PLAN.md`: order of work, decisions, issue list.
- `PROJECT_STATUS.md`: current state, strategy parameters and measured test baseline.
- `BUGS.md`: characterized behaviors and bug dispositions.
- `EXTERNAL_DATA_INTEGRATION_PLAN.md`: external-data gates and secret rules. `PHASE_2A0_DESIGN.md`: multi-market data contract.
- `AGENTS.md`: its testing policy and review rules are authoritative here too; the Codex workflow in it is no longer used.
- `trades.json`: protected paper-trading state. Tests must not change it; never commit or overwrite local paper-state changes. The app writes to the local copy, so it normally shows as modified; that does not block work.
- Runtime, gitignored: `storage/decision_audit.jsonl` (append-only audit), `trades.json.lock`, `watchlist.json`.

## Before changing code

1. Read the parts of `ARCHITECTURE.md` the task touches (§3, §4 and §34 always apply) and the matching `BUGS.md` entries; inspect `git status` and recent commits.
2. Select validation under the testing policy in `AGENTS.md`; run the full suite when shared behavior or architecture can be affected, or an explicit issue/safety gate requires it.
3. Reconcile documentation with git history: a stale status line is never more authoritative than completed commits and tests.

`ARCHITECTURE.md` is the architectural contract. Do not silently violate it; if a task conflicts with it, stop and report the conflict rather than improvising.

## Project rules

- Paper trading only unless an explicitly approved future phase changes this.
- AI must not bypass deterministic risk, accounting, persistence, or execution controls.
- Do not implement later roadmap phases unless the task explicitly approves them.
- Preserve compatibility unless the task explicitly authorizes a breaking change.
- Keep provider-specific behavior behind adapters; keep domain and trading logic independent of provider/vendor details.
- Make the smallest coherent change; no unrelated refactors, cleanup, renames, formatting sweeps, or dependency upgrades.
- Inspect only the modules the task needs; expand scope only when evidence requires it.
- Add or update tests for behavior changes and bug fixes. Never weaken or delete a test merely to make the suite pass unless the task explicitly changes the tested contract.
- Do not hide failures with broad exception handling, silent fallbacks, or skipped tests.

## Testing policy

Follow the authoritative [testing policy in AGENTS.md](AGENTS.md#testing-policy): preserve the existing Phase 1/2 tests exactly; Phase 3+ tests and validation must be minimal, behavior-focused, non-redundant, and justified by risk. Record the risk classification and validation rationale. Documentation/instruction-only changes use documentation/configuration checks. Full-suite execution follows the policy and explicit safety gates.

## Git discipline

- Branch from freshly fetched `origin/main`; never commit directly to `main` for implementation work. One GitHub issue maps to one focused branch/PR unless the issue explicitly defines inseparable steps.
- Before committing, inspect `git diff` and `git status` for unrelated user changes; do not overwrite or revert them.
- Use descriptive commit messages tied to the task/phase.

## Completion contract

A coding task is complete only when: requested behavior is implemented; relevant tests pass; the full suite is run when the change can affect shared architecture or behavior; no unrelated changes are included; architectural constraints are still satisfied; and a concise completion report states changed files, tests run/results, remaining risks, and any documentation mismatch discovered.

For tasks started through `/work-issue`, follow that skill's workflow exactly.
