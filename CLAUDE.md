# Claude Code Project Instructions

Python paper-trading analysis and decision tool: crypto from Binance public data (ccxt), daily equities (XIST/BIST, XNAS, XNYS) from Twelve Data, plus an optional Yahoo Finance adapter for XIST. No real orders are ever placed. The app opens no new positions at present: the crypto 1H strategy is retired (DEC-1, `CRYPTO_ENTRIES_ENABLED` in `config.py`), its signals are shown and recorded, and open positions run until their stop. Daily and equity scans are analysis-only. No strategy of any market has passed its test; automatic trading is on hold since 2027-01-01 and its code, tests and data stay (DEC-17, `docs/AUTO_TRADING_CHECKPOINT.md`). The work goes to a panel for daily use (M11). Direction: provider-agnostic, multi-market analysis and decision platform.

## How work is organized

- Planning and coding happen in separate chats. The planning chat turns approved decisions into GitHub issues (goal, exact scope, allowed files, acceptance criteria, validation). An implementation chat running Claude Sonnet delivers one issue at a time through `/work-issue <N>` and stops at a draft PR.
- `DEVELOPMENT_PLAN.md` holds the order of work (milestones M0 to M11), the maintainer's decisions (DEC-1 and following) and the issue list. Its section 5 has extra rules for the implementation chat: read that section, not the whole plan.
- Financial design decisions (strategy rules, parameters, risk limits, markets, timeframes) come from the maintainer. Never invent or change them; if an issue leaves one open, stop and ask.
- The maintainer decides what gets merged.
- "Phase 1" in code comments, dashboard labels and PR #150 means Financial Phase 1 (the crypto 1H strategy), not roadmap Phase 1 (modularization).

## Tech stack

- Python 3 in the project-local `.venv` (currently 3.13). No build or packaging step: no `pyproject.toml`, `setup.py` or pytest config.
- `requirements.txt` (pinned runtime packages): numpy, pandas, ccxt (core); requests (sentiment, Twelve Data); streamlit, plotly (dashboard only).
- `requirements-dev.txt`: pinned pytest, pytest-cov. `requirements-yahoo.txt`: pinned yfinance (optional, imported lazily). `requirements-bist.txt`: pinned readers of Excel files (openpyxl, xlrd), for the exchange's lists and their tests.

## Layout

- `app.py`: entry point of the strategy app; CLI under `python`, web dashboard under `streamlit run`.
- `panel.py`, started by `panel.cmd`: the panel for daily use (M11, DEC-17), a page of its own in Turkish, on this computer only.
- `trade_tool/`: the package.
  - `cli.py`, `streamlit_app.py`: terminal mode (flags, unattended loop) and the dashboard.
  - `config.py`: strategy defaults, crypto watchlist, timeframes, `trades.json` path.
  - `indicators.py`, `signals.py`: the crypto 1H trend-breakout strategy with its BTC regime, and the RSI/MACD/SMA200 signals of the daily scans; decided on closed candles only.
  - `scanner.py`, `pipeline.py`: candidate ranking and the scan → signal → decision → paper-trade flow.
  - `sentiment.py`: Fear & Greed + headline keywords; recorded by default, vetoes entries only when turned on.
  - `risk/`: deterministic risk engine (ATR sizing, portfolio caps, precision; ALLOW/REDUCE/BLOCK).
  - `decision/`: deterministic decision engine, its models, append-only JSONL audit.
  - `execution.py`, `stops.py`, `models.py`, `locking.py`: paper executor, PnL/stop math, records, file locks.
  - `market_data/`: provider contract, routing service, composition (`bootstrap.py`), validation, freshness, sessions, the XIST trading calendar (`calendar.py`, `calendars/xist.csv`), the stored BIST candles and their check (`stock_history.py`), the readers of the official BIST price files (`bist_files.py`) and lists (`bist_lists.py`), the one-time fetch of the free US prices (`us_history.py`) and the events that this source lacks or gives wrongly (`us_events.csv`, read by `us_events.py`); adapters in `providers/`; two live smoke-test modules.
  - `instruments.py`, `watchlists.py`: canonical instrument IDs (e.g. `EQUITY:XIST:THYAO`) and saved watchlists.
  - `reporting.py`, `display.py`: end-of-day report/export, Phase 1 scorecard and console output.
  - `ai/`: Phase 3A (schemas, provider contract, mock, shadow service, audit store, observer of the scan loop); only the command line imports it, for `--ai-mode shadow`.
  - `panel/`: the panel: position size and Turkish numbers (`Decimal`), state of the market, prices, the BIST 100 and the dollar rate (`turkey.py`), the calculation of the portfolio, the page (`page.py` with the sections `market_section.py` and `portfolio_section.py`), its pictures (`charts.py`, Plotly) and the daily message (`message.py`, `telegram.py`; no Streamlit there, shared words in `words.py`). Its list, its settings, the amounts of the calculator, the chat of the message and the positions entered by hand are in `storage/panel/` (gitignored). It shows and calculates, never says buy or sell, and imports no execution code.
  - `news/`: normalized news record, provider contract and an offline fake (Gate C); nothing imports it yet.
  - `stocks/`: the daily stock strategies; nothing in the app uses them. BIST (DEC-8, DEC-16): engine with its own account in TRY or US dollars, rules B1 to B6, signals, judgement, the prepared data folder and the command of the rounds; retired for good on 2026-12-27. US stocks (DEC-11): the rules U1 to U6 and `US_TERMS` for the same engine, the build of the data (`us_prepare.py`), the judgement (`us_report.py`) and the command (`us.py`); retired for good on 2026-12-30. A new version never runs on real prices before its own issue.
- `tests/`: flat pytest suite with `conftest.py`.
- `docs/`: Gate A live-validation guide and evidence; the replay evidence of the crypto strategy; the check of the BIST data; what the official BIST files hold; the evidence of the BIST test and of the US test; the checkpoint of automatic trading; the plan of the machine learning research; the studies of news sources and of US stock data; older status records.
- `.claude/`: implementer/reviewer agents and the `/work-issue` skill.
- `.agents/`, `.codex/`, `tools/automation/`: Codex skills/agents and the old orchestrator; that automation is no longer used.

## Commands (PowerShell, repo root; POSIX venv: `.venv/bin/python`)

- Setup: `py -3.13 -m venv .venv`, then `.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-dev.txt -r requirements-yahoo.txt -r requirements-bist.txt`.
- Panel: double click on `panel.cmd`, or `.venv\Scripts\python.exe -m streamlit run panel.py --server.address 127.0.0.1`.
- Daily message of the panel: `.venv\Scripts\python.exe -m trade_tool.panel.message` prints it; `--connect` stores the chat that has written to the bot, `--send` sends it there and tries three more times when Telegram cannot be reached or the price of a market is missing (both need `TELEGRAM_BOT_TOKEN`). On the maintainer's computer a task of Windows runs `--send` every day at 09:00, so never run it for a try. It never asks Yahoo and holds no amounts and no prices.
- Dashboard: `.venv\Scripts\python.exe -m streamlit run app.py`. In its multi-market section, "Stock prices from" chooses Yahoo Finance to analyse BIST (XIST) stocks without a key.
- CLI one-shot scan: `.venv\Scripts\python.exe app.py`. Flags include `--loop` (poll every 60 s), `--report`, `--risk-status`, `--no-sentiment`, `--symbols`, `--timeframe`, `--risk-*`, `--equity-*`, `--unified-daily-scan`; see `--help`. `--equity-provider yahoo` lets `--equity-analyze`, `--equity-watchlist-scan` and `--unified-daily-scan` analyse BIST (XIST) stocks without a key. `--ai-mode shadow` asks the offline mock about each cycle with an entry signal and records the answer; trades are not affected.
- `app.py --reset` wipes the paper portfolio and trade history in `trades.json` (destructive). It copies the ledger to `trades.<UTC time>.archive.json` first.
- Candle history for the replay (network, public Binance data): `.venv\Scripts\python.exe -m trade_tool.market_data.history --from 2020-10-01 --timeframe 1h` (or `4h`). Writes `storage/history/` (gitignored) under the current directory; a later run adds only missing candles.
- Replay report (offline, reads `storage/history/`): `.venv\Scripts\python.exe -m trade_tool.replay --from 2021-01-01 --to 2024-12-31`. Prints a summary and writes Markdown and JSON to `storage/replay/` (gitignored). `--evidence`, `--round-1` and `--round-2` repeat the official runs of M1-8, M2-2 and M2-3; their results are in `docs/CRYPTO_1H_REPLAY_EVIDENCE.md` and `docs/CRYPTO_STRATEGY_ROUNDS.md`. The rounds also need the 4H history, and round 2 the minutes below. A new set of rules never runs on real candles before its own issue.
- Minutes after each signal, for round 2 (network, public Binance data): `.venv\Scripts\python.exe -m trade_tool.replay.entry_minutes`. Reads the stored 4H history and writes `storage/history/entry_minutes_15m.csv`; a later run adds only the missing windows.
- BIST candles and their check (network, Yahoo Finance): `.venv\Scripts\python.exe -m trade_tool.market_data.stock_history --symbols THYAO ASELS` (or `--symbols-file <file>`, one per line). Writes `storage/history/xist/` (gitignored); each run replaces a stock's file; `--offline` checks the stored files again. The official check is `docs/BIST_DATA_CHECK.md`.
- Official BIST price files (offline, downloaded by the maintainer): `.venv\Scripts\python.exe -m trade_tool.market_data.bist_files --source <folder>`. Writes one CSV per stock and a check to `storage/history/bist/` (gitignored). The exchange allows own studies only: no row, price or volume of these files goes into the repository, an issue or a chat. What they hold: `docs/BIST_OFFICIAL_DATA.md`.
- Data of the BIST test (offline): `.venv\Scripts\python.exe -m trade_tool.stocks.prepare --source <folder>`. Adds the exchange's lists and the central bank's table and writes `storage/history/bist_test/` (gitignored), under the same rule.
- BIST rounds and last exam (offline, reads the prepared data in `storage/history/bist_test/`): `.venv\Scripts\python.exe -m trade_tool.stocks --round-1` (with `--first-year 2016` for the shorter first period), `--round-2` after CHANGE, `--last-round` for the last round of DEC-16 (B1 and B2, account in dollars), `--exam` after EXAM. Writes to `storage/replay/bist/` (gitignored); each step runs once. The official results are in `docs/BIST_STRATEGY_TEST.md`. Nothing may run on the years from 2023 on before a version may sit the last exam.
- US prices for the US test (network, Alpaca's free plan, needs the two `APCA_` variables below): `.venv\Scripts\python.exe -m trade_tool.market_data.us_history`. Stores members, daily bars, corporate actions and some minutes once under `storage/history/us/` (gitignored); an interrupted run goes on, a complete one calls nothing. Its terms allow private use only: no price of this source goes into the repository, an issue, a test or a chat. What the data hold: `docs/US_STOCK_DATA_SOURCES.md`.
- Data of the US test (offline, from the stored prices): `.venv\Scripts\python.exe -m trade_tool.stocks.us_prepare`. Writes `storage/history/us_test/` (gitignored), under the same rule.
- US rounds and last exam (offline, reads that folder): `.venv\Scripts\python.exe -m trade_tool.stocks.us --round-1`, `--round-2` after CHANGE, `--exam` after EXAM. Writes to `storage/replay/us/` (gitignored); each step runs once, and all official runs are done. The results are in `docs/US_STRATEGY_TEST.md`.
- Tests: `.venv\Scripts\python.exe -m pytest -q` (full suite); focused: append `tests/<file>.py`.
- GitHub runs the full suite on every pull request to `main` and every push to `main` (`.github/workflows/tests.yml`). Which runs count as evidence: the testing policy in `AGENTS.md`.
- Live smoke tests (network), run with the venv Python: `-m trade_tool.market_data.smoke_test_yahoo_finance` (keyless), `-m trade_tool.market_data.smoke_test_twelve_data` (needs `TWELVE_DATA_API_KEY`).
- No build step. Always use the `.venv` interpreter. A git worktree without its own `.venv` uses the one of the main checkout, called from the worktree's root: `& "$(Split-Path (git rev-parse --path-format=absolute --git-common-dir))\.venv\Scripts\python.exe" -m pytest -q`.

## Secrets and environment

- `TWELVE_DATA_API_KEY`: needed for the app's equity features, except BIST analysis with Yahoo Finance, chosen on the command line (`--equity-provider yahoo`) or on the dashboard; Yahoo is selected only explicitly (by one of these, the check of the stored BIST candles or its smoke test). `CRYPTOPANIC_API_TOKEN`: optional news headlines.
- `APCA_API_KEY_ID`, `APCA_API_SECRET_KEY`: for the fetch of the US prices and, in the panel, for SPY and US stocks (passed to the factory as `alpaca_keys`; the factory reads no environment). They belong to a paper-only account that holds no money and go to `https://data.alpaca.markets` only; no address that takes orders is ever called.
- `EVDS_API_KEY`: free key of the central bank's data system, for the BIST 100 and the dollar rate in the panel (`market_data/evds.py`). It goes in a header to `https://evds3.tcmb.gov.tr` only.
- `TELEGRAM_BOT_TOKEN`: the maintainer's own bot for the daily message. It is part of the address `https://api.telegram.org/bot<token>/...`, so `panel/telegram.py` alone uses it and no error, log or output may show it.
- `TRADE_TOOL_STATE_DIR` (optional, not a secret): the folder of a paper run, where the CLI and the dashboard keep `trades.json`, its lock file and `decision_audit.jsonl`. The folder has to exist, the app does not create it; not set or empty, these stay where they were before.
- Code reads process environment variables only; nothing loads `.env`. Never commit secrets (`.env`, `.streamlit/secrets.toml` are gitignored).

## Critical files

- `ARCHITECTURE.md`: architectural contract and roadmap.
- `DEVELOPMENT_PLAN.md`: order of work, decisions, issue list.
- `PROJECT_STATUS.md`: current state, strategy parameters and measured test baseline; records of older work are in `docs/PROJECT_STATUS_HISTORY.md`.
- `BUGS.md`: characterized behaviors and bug dispositions.
- `EXTERNAL_DATA_INTEGRATION_PLAN.md`: external-data gates and secret rules. `PHASE_2A0_DESIGN.md`: multi-market data contract.
- `AGENTS.md`: its testing policy and review rules are authoritative here too; the Codex workflow in it is no longer used.
- `trades.json`: protected paper-trading state. Tests must not change it; never commit or overwrite local paper-state changes. The app writes to the local copy, so it normally shows as modified; that does not block work.
- Runtime, gitignored: `storage/decision_audit.jsonl` (append-only audit), `storage/ai_audit.jsonl` (only with `--ai-mode shadow`), `trades.json.lock`, `watchlist.json`.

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
