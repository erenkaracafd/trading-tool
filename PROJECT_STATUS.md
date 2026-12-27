# Project Status — Operational Checkpoint

**Dated:** 2026-12-27
**Reviewed merged base:** `main` at `293a1c6` (PR #211, merged 2026-12-27; M4-3, the AI shadow
service in the loop).
**Evidence used:** current code and tests, merged history through PR #211, GitHub issues #133,
#203 and #206 and the GitHub run of `main` at `293a1c6`.

| Area | State |
|------|-------|
| Phase 2D risk engine | Final-closed (#114 / PR #115) |
| Phase 2E decision engine | Final-closed (#128 / PR #129) |
| Gate A market data | Cleared for XIST daily through Yahoo Finance (#132 / PR #143, 2026-09-28) |
| Financial Phase 1: crypto 1H strategy | Merged (PR #150, 2026-12-25); the replay's outcome is CHANGE (M1-8, [evidence](docs/CRYPTO_1H_REPLAY_EVIDENCE.md)); rounds 1 and 2 of the versions NOT KEEP, so DEC-1 retires the strategy (M2-2, M2-3, [rounds](docs/CRYPTO_STRATEGY_ROUNDS.md)); since M2-4 (#202) the app opens no new crypto positions |
| Development plan | M0 delivered (#153, #154); M1 complete, M1-1 to M1-8 delivered (#155, #156, #157, #158, #159, #160, #161, #162), with the correction #179; M2-1 and M2-2 delivered (#183, #187: round 1 of the versions, NOT KEEP); M2-3 delivered (#192, #196: limit orders, then round 2 of the versions, NOT KEEP); M2-4 delivered (#202); M3-1, M3-4 and M3-6 delivered (#184, #185, #186); M4-1 to M4-3 delivered (#147, #199, #206); M4-4 delivered (#133 closed); M5-1 delivered for the command line (#195); M5-3 delivered (#203: the trading calendar of Borsa Istanbul) ([DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md)) |
| Phase 3A AI foundation | Complete (#133, closed 2026-12-27): schemas and mock (#144), shadow service (#147), audit store (#199) and the loop of the command line with the mock (`--ai-mode shadow`, #206). No vendor adapter |
| ML research R0 | Not started (#148) |
| Codex workflow and automation queue | Not in use since 2026-12-20 |

**Next step:** the groundwork for BIST: the check of the stock data (M5-2) and the dashboard part of
M5-1. Then the maintainer decides the BIST strategy (DEC-8). M3, the paper run, waits for a strategy
that has passed its replay.
[DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md) holds the order of work, the maintainer's decisions
and the issue list; the implementation chat takes one issue at a time.

**Purpose:** Concise operational status checkpoint. Dynamic status facts (test baseline, protected-data hash, provider scope, automation state) live here so that the long-lived architecture contract (`ARCHITECTURE.md`) and the Phase 2A0 design contract (`PHASE_2A0_DESIGN.md`) remain stable. Where this file and stale prose in long-lived documents conflict, this checkpoint and the code/git history win.

## Current baseline

- Full suite on `main` at `293a1c6` (PR #211)
  ([GitHub run 52047159842](https://github.com/erenkaracafd/trading-tool/actions/runs/52047159842)):
  **2,901 passed**.
- Since #154 GitHub runs the full suite on every pull request to `main` and every push to
  `main` (`.github/workflows/tests.yml`: `windows-latest`, Python 3.13, the three
  requirements files, read-only token, no secrets). The results are on GitHub; which runs
  count as evidence is in the testing policy of [AGENTS.md](AGENTS.md#testing-policy).
- Execution mode: **paper trading only**. No real-money execution path exists.
- Protected `trades.json`: the tracked file is unchanged. The SHA-256 of a Windows (CRLF)
  checkout is `4244808462B50B38DAD6B9D66DDE60A71E3BEFF0D7243FBD4649CFB29017A271`.
  Running the app writes the maintainer's paper ledger into the working copy, so a local
  difference is normal. Never commit, reset or overwrite it.

## M1-1: simulated clock and in-memory state (#155)

Groundwork for the replay (M1): the paper path can run at a simulated time without touching
the disk. The app passes neither argument below, so it behaves as before.

- `TradeExecutor` takes an optional `clock`, a function that returns an aware UTC time. It
  dates entries, trades, the daily baseline, today's realized result and, through
  `evaluate_and_trade_all`, the decision plan. Without it the real time is read at each call.
  A corrupt-file backup name keeps using the real time.
- `storage_path=None` keeps the state in memory: no state, lock, temporary, backup or audit
  file is read or written.
- The clock does not cut the market data: the caller has to pass only candles known at the
  simulated time (the replay runner, M1-6).

## M1-2: candle history store (#156)

The candles the replay (M1) judges the strategy on. The app does not use them.

- `python -m trade_tool.market_data.history --from 2020-10-01 --timeframe 1h` (or `4h`) stores
  closed candles of the eight pairs under `storage/history/` (gitignored, relative to the
  working directory): one CSV and one manifest (first and last candle, count, gaps, SHA-256)
  per pair and timeframe. A later run adds only the candles that are missing before or after
  the stored ones.
- `providers/ccxt_history.py` asks for up to 1,000 candles at a time (no more than the range
  holds, since #192), cuts at the exchange's server time and retries `ccxt.OperationFailed` (network errors and "try again" answers) 4 times;
  other exchange errors are not retried. A pair that still fails keeps its file as it was;
  the others continue and the command exits with 1.
- `load_history(symbol, timeframe, start, end)` returns `start <= open time < end` with the
  columns and UTC index of `DataFetcher.fetch_ohlcv`. It refuses a file that does not match
  its manifest, candles out of order, impossible prices and a range that is not inside the
  download.
  Nothing is repaired; gaps are recorded, not filled.
- Downloaded on 2026-12-26 from 2020-10-01: 54,639 1H and 13,664 4H candles per pair. The 1H
  files lack 20 candles in 10 gaps between 2020-11-30 and 2023-03-24, the same for all eight
  pairs; the 4H files have no gap. The data is not in the repository.

## M1-3: entry at the live price (#157)

Paper results no longer hold an entry price that was no longer available (DEC-2).

- An entry of `evaluate_and_trade_all` uses the live price of the cycle that opens it for its
  size, its first stop (2x ATR14 of the signal candle away) and its recorded price. Before, it
  was booked at the closing price of the signal candle.
- With the strategy settings (`trailing_stop`, as the app passes them), an entry is allowed up
  to `max_entry_delay_minutes` (10) after its signal candle closed, by the executor's clock; the
  close is that candle's open time plus the timeframe, also after a gap. Later it is refused,
  whatever held it back before: reason `BLOCK_STALE_SIGNAL`, outcome `BLOCKED_STALE`, not tried
  again on this candle. Without the settings there is no time limit.
- `extract_candidates` marks a late candidate and `plan_decisions` blocks it from that mark, so
  the replay of the audit reaches the same plan.
- Not changed: exits, and `evaluate_and_trade_symbol`, which the app does not call. No version
  passed the rounds, so the app takes no 4H rules and no 15 minutes for them (M2-4).

## M1-4: stops on closed candles (#158)

A stop reached while nobody looked, between two cycles or while the app was off, is now found
and booked (DEC-2).

- With the strategy settings, on their 1H timeframe, a cycle first takes each held pair's
  closed candles after its last processed one, oldest first, starting with the candle in which
  the position was opened. A candle that opened beyond the stop closes the position at that
  opening price (in the candle of the entry at the stop, because its opening price is older
  than the position), one that reached the stop at the stop price. Otherwise the stop is
  trailed with this candle (highest high since the entry - 2.5x its ATR14, SHORT mirrored) and
  the next one follows.
- The exit is dated to the last second of its candle, so it counts for that day; exits of
  several pairs are booked in the order of time, and each note names its candle. They happen
  before the planning snapshot, so the audit format is unchanged, and a signal on that candle
  can still open a trade in the same cycle.
- Moved stops, last processed candles and exits are saved together, under the ledger lock.
  With the strategy settings nothing else moves `last_processed_ts` of a held pair, so a cycle
  on another timeframe or with older data does not make a candle count twice.
- The app loads 1,000 candles, about 40 days. After a longer break the check starts with the
  oldest one and prints a warning; a stop reached before it is not found.
- Not changed: the check against the live price, take-profit prices, positions with percentage
  stops, and `update_trailing_stops`, which the app no longer calls.

## M1-5: position size (#159)

A trade risks 0.5% of the account, and none opens much smaller than planned (DEC-1, DEC-4).

- The default of `max_risk_per_trade_pct` is 0.5 (before, 1.0); the CLI and the dashboard take
  it from there, and a value set by flag or input still applies.
- The optional `min_planned_risk_share` of `RiskConfig` blocks an entry whose risk, after cash,
  exposure and open risk have reduced it, is below that share of the configured risk per trade:
  reason `BLOCK_RISK_BELOW_MINIMUM`, outcome `BLOCKED_RISK`, not tried again on this candle.
  Rounding to the exchange's step size comes afterwards and does not count.
- The CLI and the dashboard set it to 0.35 (`MIN_PLANNED_RISK_SHARE` in `config.py`). It is off
  by default and written into a record only when set, so older audit records load with their
  stored risk and without the rule, and replay as they were made.
- Not changed: flags and input fields, other limits, the order of competing entries, and the
  "1% risk per trade" in the description of `Phase1Criteria`, which changes with DEC-3.

## M1-6: replay runner (#160)

The replay of the crypto 1H rules over stored candles, which M1 judges the strategy with. The
app does not use it.

- `trade_tool/replay/runner.py`: `load_candles(start, end)` reads the stored history of the
  watchlist with at least 1,000 candles before `start`; `run_replay(candles, start, end)`
  returns the trades the app would have made. It calls `compute_btc_regime`,
  `compute_trend_breakout_signals` and `evaluate_and_trade_all` with a `RiskEngine` and an
  in-memory `TradeExecutor`, and adds no trading rule.
- One step per candle, at the opening of the next one, whose opening price is the live price.
  A pair's frame holds its last 1,000 candles, of the unfinished one only the opening price; a
  pair without a candle at a step is left out.
- The costs of both fills (0.08% each by default) come off the cash the moment a trade closes:
  an executor of the replay, which extends `TradeExecutor`, takes them before anything else opens
  in that cycle. Until #179 they came off after the cycle, so a position opened in the same cycle
  could spend that money first, leave the free cash below zero and stop the run. The result also
  holds the open positions, the number of entries that the minimum risk of M1-5 skipped, the
  settings and a SHA-256 of the candles.
- Indicators and signals are calculated once over the whole history, not once per step, except
  the BTC regime: each step takes it from its last 1,000 candles, as the live scan does. Its
  EMA400 does not settle within them, so over the whole history the label changes some hours
  earlier or later. The entry signals equal the live scan's on all 12,653 candles of the eight
  pairs in 2021-2024 that can carry an entry (a breakout in the direction of the regime), and
  signals and regime are equal at 3,188 sampled candle times (25,480 pair-hours).
- At the computer's normal speed one year with the eight pairs takes about half a minute, and
  2021-2024 on one account a few minutes. On 2026-12-26 that four-year run took 17 minutes
  while the computer ran about six times slower than usual. Most of the time is the app's own
  cycle: its daily-loss check reads the whole trade log at every step, so a long run slows down
  as trades add up.
- DEC-1 uses the period from 2025 on once: the replay first ran it in M1-8 (#162).

## M1-7: replay report (#161)

One command that turns a replay into a report a person can judge. The app does not use it.

- `python -m trade_tool.replay --from YYYY-MM-DD --to YYYY-MM-DD` replays those UTC days, the
  last one included, prints a summary and writes one Markdown and one JSON file under
  `storage/replay/`, named after the period. The JSON also holds the list of trades.
- `--evidence` runs both periods of DEC-1, the later one up to the end of the last full month,
  prints KEEP, CHANGE or RETIRE and writes both results and the outcome into one pair of files.
- The figures of DEC-1 come first, with the KEEP limits marked as met or missed; the number of
  trades only for a period of DEC-1. Below them, without effect on the result: the standard error
  of the average R, the profit factor in R, trades per month, positions open at the end, entries
  skipped by DEC-4, the funding estimate of DEC-1, the same trades at half and at double cost,
  how many windows of 40 trades break the limits of DEC-3, and tables by year, quarter, side and
  pair.
- The limits of DEC-1 and DEC-3 stand in one place in `trade_tool/replay/report.py`, with the
  trade numbers for 1H and for 4H candles. The command runs the strategy's own 1H candles.
- The command reads `storage/history/` under the working directory. A missing or too short
  history ends it with the loader's message and exit code 1, and no file is written.
- The header names the commit, the settings, the period and the candle fingerprint, and says when
  files under `trade_tool/` differ from the commit.
- The official run is M1-8 (#162), below.

## M1-8: evidence report (#162)

The first official replay run of the current rules, made on `650085a`.

- Outcome under DEC-1: **CHANGE**. After costs, both periods miss the KEEP limits for the profit
  factor (0.995 in 2021-2024 and 0.923 from 2025), the average R (+0.009 and -0.024) and the
  maximum drawdown (46.14% and 48.89%). Before costs the profit factor is 1.155 and 1.106.
- The figures, the commands that repeat the run, the check of the tool and the limits of the
  method are in [docs/CRYPTO_1H_REPLAY_EVIDENCE.md](docs/CRYPTO_1H_REPLAY_EVIDENCE.md).
- From this run on, no limit of DEC-1 changes. CHANGE means that the versions V1 to V6 are tried
  (M2).

## M2-1: versions as data (#183)

Groundwork for round 1 of DEC-1. No version has run on real candles.

- `TrendBreakoutConfig` has two optional entry conditions, off by default and not set by the app:
  `min_volume_ratio` (the signal candle's volume is above this many times its 20-candle average)
  and `min_atr_pct` (ATR14 is at least this percentage of the signal candle's close). They count
  for LONG and SHORT, and a missing value gives no entry.
- `trade_tool/replay/versions.py` holds V1 to V4 as data. What their rows in DEC-1 do not name
  comes from the app's own settings. V5 and V6 are those of round 2 (M2-3).
- `load_candles` needs 1,000 candles before the start, or five times the longest EMA of the rules
  when that is less: 500 for V1 and V4.
- `python -m trade_tool.replay --round-1` carries out round 1: V1 to V4 on 2021 to 2024, then the
  best one once on the later period, only if it meets all KEEP limits of the first. The outcome is
  KEEP or NOT KEEP, followed by ADOPT, ROUND 2 or RETIRE. It reads the 1H and the 4H history.
- Every report now says how many first stops lie on the lower and on the upper limit of their
  distance (0.5% and 8% of the entry price), as information only.

## M2-2: round 1 (#187)

The official run of round 1 of DEC-1 (V1 to V4), made on `dfb453c`.

- Outcome: **NOT KEEP**. The best version is V4 (4H candles with wider stops), the only one that
  meets all KEEP limits in 2021-2024: profit factor 1.353 after costs, average R +0.194, maximum
  drawdown 12.52%. In the later period (2025-01-01 to 2026-11-30), used once for V4, it misses the
  profit factor (0.902) and the average R (-0.034).
- DEC-1 leads to round 2 (M2-3): V4 has a profit factor of 1.426 before costs in 2021-2024.
- The figures of all four versions, the commands that repeat the run and the limits of the method
  are in [docs/CRYPTO_STRATEGY_ROUNDS.md](docs/CRYPTO_STRATEGY_ROUNDS.md).

## M2-3: limit orders and round 2 (#192)

The code for the official run of round 2 (next section), merged before V5 and V6 ran on real
candles.

- `python -m trade_tool.replay.entry_minutes` takes every signal candle of V4 in both periods of
  DEC-1 (the later one up to the last full month) from the stored 4H candles and downloads the 15
  one-minute candles after its close. One row for each window (pair, opening time, number of
  candles, lowest low, highest high) goes to `storage/history/entry_minutes_15m.csv`, with a
  manifest and its SHA-256. A later run downloads only the missing windows; a window without any
  candle is kept as such. A changed file is refused.
- `run_replay` takes limit orders, off by default. An order stands at the signal candle's close
  for the minutes of its window and is filled only when the price trades beyond it. The app's own
  cycle plans it with the limit as the pair's live price, so ranking, size, first stop (from the
  limit) and risk limits are the app's. An order that is not filled keeps its place, its cash and
  its share of the risk until the step is over, then it leaves no trace. The entry pays the cost
  of the limit order, the exit the usual one. Without limit orders the runs are as before.
- V5 is V4 with limit orders at 0.03% for the entry, V6 is V5 with 0.75% risk per trade.
- `python -m trade_tool.replay --round-2` runs V5 and V6 on 2021 to 2024, then each that meets
  all KEEP limits there once on the later period, and writes its reports to
  `storage/replay/round2_...`. The outcome is KEEP with V5 when it meets all limits in both
  periods, otherwise with V6 when it does, otherwise NOT KEEP, followed by ADOPT or RETIRE.
- Its reports show both costs and the orders placed and filled, and name the file of the minutes
  (SHA-256, windows, windows without a candle), which the candle fingerprint does not cover. The
  summary of every run now has `orders`, empty without limit orders, so the JSON of round 1 gets
  the key `"orders": null`.

## M2-3: round 2 (#196)

The official run of round 2 of DEC-1 (V5 and V6), made on `e0502b3`.

- Outcome: **NOT KEEP**. Both versions meet all KEEP limits in 2021-2024 (V5: profit factor 1.316
  after costs, average R +0.180, maximum drawdown 12.20%; V6: 1.297, +0.180 and 17.85%). In the
  later period (2025-01-01 to 2026-11-30) both miss the profit factor (V5 0.911, V6 0.893) and the
  average R (-0.030).
- Of the limit orders, 760 of 805 were filled in 2021-2024 and 334 of 362 in the later period.
- DEC-1 retires the strategy: no version of either round reaches KEEP, and none is added after a
  result is known. The application carries this out since M2-4 (next section).
- The figures, the commands that repeat the run and the limits of the method are in the part
  "Round 2" of [docs/CRYPTO_STRATEGY_ROUNDS.md](docs/CRYPTO_STRATEGY_ROUNDS.md).

## M2-4: no new crypto positions (#202)

The application carries out DEC-1 after the rounds.

- `CRYPTO_ENTRIES_ENABLED = False` in `trade_tool/config.py`. The command line (also `--loop`) and
  the dashboard pass it to `evaluate_and_trade_all` as `entries_enabled`, which is on by default.
  No option and no switch changes it; an approved new strategy sets it back.
- An entry signal is still found, ranked and written into the decision audit, and is refused before
  every other check: reason `BLOCK_ENTRIES_DISABLED`, outcome `NO_ACTION`, not tried again on the
  same candle. The mark stands in the audit snapshot, so `replay_decision_snapshot` reaches the
  same plan.
- Exits are unchanged: stops on closed candles and at the live price, and trailing. An open
  position of an older ledger is managed until its stop.
- The command line says it once for each scan; the dashboard shows a notice at the top and in the
  text about the strategy.
- Not changed: the replay (it keeps the default, so the documented runs can be repeated), the
  daily and stock scans (they open nothing), the ledger, the strategy's rules and scorecard, and
  `evaluate_and_trade_symbol`, which the app does not call.

## M3-1: state folder (#184)

A paper run can keep its ledger outside the code folder, so that it goes on while the code is
being developed.

- With `TRADE_TOOL_STATE_DIR` set, the CLI and the dashboard keep `trades.json`, its lock file
  and the decision audit (`decision_audit.jsonl` and its own lock file) in that folder. Not set
  or empty, everything stays as before: `trades.json` in the working directory and the audit
  under `storage/`.
- A folder without a ledger starts a new one. To carry on a run, copy its `trades.json` into
  the folder first.
- A folder that does not exist, or a path that is a file, stops the CLI with exit code 2 and the
  dashboard with an error on the page, before the ledger is opened and before anything is
  fetched. The app does not create the folder, so a typing error cannot start an empty ledger.
  CLI modes that open no ledger (the equity modes and the unified daily scan) do not check it.
- `config.py` reads the variable once, when it is imported, so it has to be set before the app
  starts. The test suite removes it before it imports the app.
- Not moved: `watchlist.json`, the candle history and the replay reports under `storage/`. The
  tracked `trades.json` is unchanged.

## M3-4: ledger safety (#185)

A reset or a blocked file should never lose a trade record.

- A reset (the dashboard button and `app.py --reset`) first copies an existing ledger to
  `trades.<UTC time>.archive.json` next to it; the name follows the ledger's. If the copy or the
  new ledger cannot be written, nothing is reset: the CLI ends with exit code 2 and the
  dashboard shows an error. The app does not delete archives; they are gitignored.
- A save whose replace is blocked (on Windows while another program has the ledger open) is tried
  again for about one second. Then the warning of before is printed and the change stays in
  memory until the next save.
- The pipeline records the last processed candle through `TradeExecutor.mark_processed`: under
  the ledger lock, after the file has been read again. A cycle no longer overwrites a trade of a
  second process on the same ledger.
- A ledger that cannot be read is not taken for a corrupt one: the app warns and writes nothing
  over it until it has read it. A process that starts in that time shows an empty portfolio.
- Limit: a change whose save was given up exists only in that process. It is lost if the process
  ends before its next save, or if another process writes the ledger in between.
- Unchanged: the ledger format. The replay and other in-memory runs read and write no file.

## M3-6: give up quickly when Binance does not answer (#186)

- In the crypto scan through `MarketDataService`, after two `NetworkError` failures in a row the
  exchange is not asked again in that scan. Each remaining pair gets an error text that says so,
  and so does the BTC regime pair when it would be fetched on its own (new entries are then
  blocked, exits are not).
- The next scan starts a new count, so stops of pairs that were not fetched are checked then. A
  success or an error of another kind also starts the count again; one failure changes nothing.
- With a Binance address that does not answer, the scan of the 8 watchlist pairs took 14.5 s
  instead of 57.3 s.
- Unchanged: the `DataFetcher` path and the multi-market analysis scan.

## M4-1: AI shadow service (#147)

- `trade_tool/ai/service.py`: `AIShadowService` asks one injected `AIProvider` about an already
  built `AIRequest` and checks the answer against it. `DISABLED`, the default, asks and records
  nothing; `SHADOW` returns accepted, provider error, invalid response or timeout.
- At most `max_attempts` calls per request (default 2), tried again at once; the first valid
  answer in time ends the call.
- The timeout (default 20 s) is handed to the provider, and a later answer is discarded. A
  provider that hangs is not interrupted: the hard deadline belongs to the network client of a
  later adapter.
- One record per call, in memory only (the newest 1,000). Each attempt holds the usage its answer
  reported, also a discarded one; the record's own usage is that of the accepted answer. Of an
  error only the class name is kept.
- Only the command line uses the service, since M4-3 (below): paper trading is unchanged, and
  there is no vendor adapter.

## M4-2: durable AI audit store (#199)

- `trade_tool/ai/audit.py`: `AIAuditStore` appends one JSON line for each shadow call that reached
  a provider: the call record with its attempts and usage, and for an accepted answer its
  observation. No snapshot, plan, error text, prompt or key.
- Writes go under `ai_audit.lock` and are synced to disk. Reading refuses a torn, blank or unknown
  line with its number.
- `ai_audit_path` puts `ai_audit.jsonl` beside the ledger (or in `storage/`), like the decision
  audit. The command line writes it with `--ai-mode shadow` (M4-3).

## M4-3: the shadow service in the loop, with the mock (#206)

- `--ai-mode` of the command line, for the crypto scan and its `--loop`: `disabled` (the default)
  or `shadow`. `shadow` asks the offline mock, the only provider there is, and is refused together
  with `--report`, `--reset`, `--risk-status`, an equity command or `--unified-daily-scan`.
- A cycle whose planned decisions hold an entry candidate is asked about once, approved or not, so
  refused signals are too while crypto entries are off. The request carries the snapshot and the
  planned plan of that cycle; the outcome goes into `ai_audit.jsonl` beside the ledger.
- The question comes last, after the trades and the decision audit are saved and the scan is
  printed, and one line on the console tells its outcome. A failing provider or an audit file that
  cannot be written leaves that line, and the loop goes on. No answer has any effect.
- `evaluate_and_trade_all` leaves the audit of its cycle in `executor.last_cycle_audit`, None when
  there was none; `CycleObserver` (`trade_tool/ai/loop.py`) asks about it. Without the option the
  app loads nothing of `trade_tool.ai`.
- Not changed: the dashboard. There is no vendor adapter, prompt or key.

## M4-4: closeout of Phase 3A (#133)

Every point of the acceptance list of #133 is met; the evidence, point by point, is in a comment
there. Two things are left for the first vendor adapter (M4-5): a hard deadline in its network
client, because the service does not interrupt a provider that hangs, and a decision whether a
signal that is tried again on the same candle is asked about again.

## M5-1: BIST analysis without a key, command line (#195)

- `--equity-provider` (`twelve-data`, the default, or `yahoo`) chooses the source of
  `--equity-analyze`, `--equity-watchlist-scan` and `--unified-daily-scan`. Nothing switches
  sources on its own.
- With `yahoo` no Twelve Data key is read or passed on. Yahoo serves XIST only: a US stock gets
  an error of its own and the other lines still appear. `--equity-search` and the option without
  one of the three commands are refused.
- Stocks stay analysis-only: no position, no ledger. The dashboard is unchanged (a second issue).
- Live check on 2026-12-27 without a key: THYAO, ASELS and KCHOL each returned 300 daily candles
  up to 2026-12-25 (the exchange was closed for the weekend).

## M5-3: trading calendar of Borsa Istanbul (#203)

- `trade_tool/market_data/calendars/xist.csv` lists the 186 weekdays from 2013 to 2027 on which the
  exchange held no session or only the morning one (153 closed, 33 half), each with its official
  source. 2023-02-08 counts as closed, because the exchange cancelled the trades of that day.
- `day_kind(venue, day)` in `trade_tool/market_data/calendar.py` answers `full`, `half`, `closed` or
  `unknown`. A year that the file does not cover and a venue without a file are unknown, never
  guessed. The file is checked when it is read: a year without one of its fixed holidays or a feast
  is refused.
- Compared with the daily candles of large stocks: nobody traded on a closed day, and the three open
  days without data (2016-01-22, 2020-03-11 and 2024-04-09) are gaps of the source.
- Nothing in the app uses the calendar yet; the check of the BIST data (M5-2) will.

## Financial Phase 1 — crypto 1H strategy (PR #150)

The maintainer's first set of financial design decisions: crypto 1H, paper trading only. It
is not roadmap Phase 1 (modularization). Changing a value below is a financial decision, not
an implementation detail.

Retired on 2026-12-27 (M2-4): the app shows the signals of these rules and opens no position from
them.

| Rule | Value | Code |
|------|-------|------|
| Universe | BTC, ETH, SOL, XRP, DOGE, ADA, AVAX, LINK against USDT; reviewed every 3 months | `config.py` |
| Entry | Closed 1H candle beyond the previous 20-candle high (LONG) or low (SHORT), right side of EMA200, ADX14 above 20; booked at the live price, up to 10 minutes after that candle closed | `config.py`, `signals.py`, `decision/engine.py` |
| BTC regime | BULL when close and EMA100 are above EMA400, BEAR when both are below; anything else opens no new positions | `signals.py` |
| Competing entries | Fewest ATR14 past the level, then volume / SMA20 volume, then the fixed liquidity order | `signals.py`, `decision/engine.py` |
| Initial stop | 2x ATR14, kept between 0.5% and 8% of price | `risk/config.py` |
| Exit | 2.5x ATR14 trailing stop that only tightens; no fixed take-profit by default. Every closed candle is checked once against it (reached: out at the stop; opened beyond: out at the open), and the live price at each cycle | `stops.py`, `execution.py` |
| Position size | 0.5% of equity at risk per trade, no entry below 35% of that once cash or a limit reduced it, at most 4 positions, total open stop risk at most 6% | `risk/config.py`, `risk/portfolio.py`, `config.py` |
| Exposure | Notional at most 150% of equity, gross and per direction; 1.5x isolated margin on crypto | `risk/config.py` |
| Daily loss | No new entries after a realized loss of 5% of start-of-day equity | `risk/config.py` |
| Sentiment | Recorded; blocks entries only when the veto is turned on | `config.py` |
| Verdict | Needs 60 closed trades. PASS: profit factor at least 1.15, net above 0, max drawdown at most 18%. EMERGENCY STOP: drawdown above 22%, more than 14 losses in a row, or profit factor below 1.0 after 60 trades | `reporting.py` |

Decided on 2026-12-25 and not in the code yet
([DEVELOPMENT_PLAN.md, section 4](DEVELOPMENT_PLAN.md#4-decisions-the-maintainer-makes)): new
criteria for the paper run (DEC-3). The table describes the code; it changes with the issue
that builds this decision.

Not delivered with it: the LLM shadow risk score (its service is #147), a maker / 1.5%-risk
profile, and a check of realized against planned cost (paper fills carry no fees, so the
scorecard charges a modeled 0.08% per fill).

## Checkpoint of 2026-10-01 (historical)

Kept as recorded. The table at the top of this file is current.

**Dated:** 2026-10-01
**Reviewed merged base:** `main` at `aa1b41e0cff320328ad4ac9967947d28c68494c3`
(PR #143, owner-accepted and merged 2026-09-28; #132 closed).
**Evidence used:** current code/tests and merged history through PR #143, the owner
selection and accepted operational/licensing risks on #136, and accepted #132 validation.
**Current dependency:** accepted #132 / merged PR #143 -> #144 schema/protocol/mock
foundation -> separately planned bounded SHADOW service and metadata/audit work under #133.
Issue #130 remains the [external-data integration roadmap](EXTERNAL_DATA_INTEGRATION_PLAN.md)
owner. #136 remains open despite its recorded owner decision: an administrative
status mismatch, not an outstanding provider-selection decision.

**Phase 2D Status:** FINAL CLOSED = YES (closed per issue #114 / PR #115). Another Phase 2D issue needed = NO.
**Phase 2E Status:** FINAL CLOSED = YES (closed per issue #128 / PR #129, commit `8cc26905009183cdd1098945c5ac82b45c789b93`). Another Phase 2E issue needed = NO.
**Gate A Status:** **CLEARED for the accepted bounded representative scope** by
owner acceptance, PR #143 merge on 2026-09-28, and verified #132 closure. Yahoo smoke
on 2026-09-28: PASS (THYAO, ASELS, TUPRS; exactly 300 VALID CURRENT candles each);
earlier Twelve Data smoke: FAIL. The [final evidence](docs/GATE_A_FINAL_DISPOSITION.md)
preserves the pre-acceptance observation. Acceptance does not establish universal
coverage, reliability/SLA guarantees, or authoritative holiday/half-day calendars.
  * Implementation completed for offline-tested smoke test (`python -m trade_tool.market_data.smoke_test_twelve_data`) requesting `AdjustmentPolicy.SPLIT_ADJUSTED`, reporting search verification, direct-fetch coverage, and conservative freshness separately, requiring full PASS on all representative symbols.
  * Strict daily OHLCV validation (`validate_daily_ohlcv`) enforcing monotonic UTC timestamps, numeric finiteness, strictly positive prices, non-negative volume, and OHLC invariants.
  * Conservative session and freshness diagnostics (`diagnose_equity_daily_freshness`) respecting static XIST regular-session template with explicit holiday/half-day limitations (Mon-Fri 10:00-18:10 Europe/Istanbul), avoiding false weekend/closed-market stale alerts.
  * Provider health classification (`ProviderHealthStatus`) and safe error category mappings without secret leakage.
  * `.env.example` template added and manual validation guide documented (`docs/GATE_A_BIST_LIVE_VALIDATION.md`).
  * Live validation was performed on 2026-09-04: THYAO passed end to end with 30 valid, current, split-adjusted daily candles; ASELS and TUPRS search results were VERIFIED, but both daily fetches failed with `InstrumentNotFoundError`. The representative smoke result was FAIL; see `docs/GATE_A_BIST_LIVE_RESULT_2026-09-04.md`.
  * That historical Twelve Data run validated one instrument path only; no exact plan or commercial cause is inferred. The later Yahoo evidence was accepted through PR #143 and #132 is closed.
  * The secret was not stored. No equity execution occurred, and protected `trades.json` remained untouched.
**Phase 3A Status:** IN PROGRESS (tracked by issue #133). Issue #144 supplies only
the offline schema/protocol/mock foundation. Runtime SHADOW processing and full
Phase 3A acceptance remain pending; no application AI mode is activated.

- Issue #144 pre-edit baseline on the reviewed merged base: decision models/audit/
  hardening/stabilization/pipeline **120 passed in 1.31s**; full suite
  **2,394 passed in 84.92s**. Post-change evidence is recorded below.

## Issue #144 Phase 3A foundation

- Frozen version-1 requests carry canonical detached snapshot/plan JSON and SHA-256
  fingerprints. Construction and deserialization reuse public decision model,
  planned-audit, and authoritative replay validation; no baseline plan is replaced.
- Frozen responses contain bounded observations, explicit request linkage and
  provider/model/prompt identity, UTC timestamps, and optional known usage/cost.
  Unknown usage stays absent. Strict keys, versions, finite JSON, and baseline
  consistency are enforced before use.
- Provider protocol and a deterministic keyless offline mock are available. The
  mock reports INSUFFICIENT_DATA and has no trading authority or persistence.
  DISABLED/SHADOW are vocabulary only; timeout input validation does not implement
  deadline enforcement. Existing deterministic modules do not import the AI package.
- Offline tests cover ordinary approved risk/allocation and empty cycles, final
  audit/replay invariance, detached nested data, strict invalid data rejection,
  response linkage and optional usage. Post-change validation with project-local
  `.venv\Scripts\python.exe`: `-m pytest -q tests/test_ai_schemas.py
  tests/test_ai_provider.py`: **85 passed in 0.29s**; `-m pytest -q
  tests/test_decision_models.py tests/test_decision_audit.py
  tests/test_decision_hardening.py tests/test_decision_stabilization.py
  tests/test_decision_pipeline.py`: **120 passed in 1.10s**; `-m pytest -q`:
  **2,479 passed in 22.98s**, no failures or skips. Compile, diff, encoding and
  exact seven-path scope checks passed. Independent review and committed-SHA
  validation remain publication gates, recorded in the PR handoff.
- Protected `trades.json` SHA-256 remains
  `4244808462B50B38DAD6B9D66DDE60A71E3BEFF0D7243FBD4649CFB29017A271`.
- Next dependency: separately reviewed SHADOW service and metadata/audit work
  under #133. Runtime no-op/SHADOW modes, enforced timeouts/retries, visible failures,
  latency/retry accounting, durable AI audit, application integration and full
  acceptance are deferred. No vendor adapter, credentials or prompts are added.
- Historical architecture stage/provider inventories and BUGS runtime-dependency
  prose are dated mismatches, not contract changes; excluded files remain unchanged.

## Historical issue #132 validation checkpoint (2026-09-28)

- Remeasured on 2026-09-28 in the isolated issue #132 branch from
  `main@82b25e86d1ec9407359e8ab2684df246519f9f92`, project-local Windows
  virtual environment, Python **3.13.15**, `yfinance==1.7.0`.
- Pre-edit focused baseline: `.venv\Scripts\python.exe -m pytest -q
  tests/test_yahoo_finance_provider.py tests/test_yahoo_finance_smoke.py
  tests/test_market_data_bootstrap.py tests/test_gate_a_market_data.py`:
  **188 passed in 7.55s**. Full baseline: `.venv\Scripts\python.exe -m pytest -q`:
  **2,394 passed in 32.80s**; no failures or skips reported.
- Measured post-documentation checks using the same commands: focused
  **188 passed in 2.75s**; full **2,394 passed in 21.06s**; no failures or skips.
  `.venv\Scripts\python.exe -m compileall -q app.py trade_tool` and
  `git diff --check` passed (exit 0). Exact two-path scope and UTF-8/encoding checks
  passed. Independent reviewer verdict and validation bound to the committed
  publication SHA must be recorded in the draft PR before publication.
- Fresh live Yahoo smoke `--limit 300`: **PASS**, exit 0, run started
  `2026-09-28T13:10:36.6419842Z`. THYAO, ASELS, and TUPRS each returned exactly
  300 VALID CURRENT daily candles. Session OPEN; latest daily bars may be forming.
  See [final disposition evidence](docs/GATE_A_FINAL_DISPOSITION.md).
- Protected worktree `trades.json` SHA-256 before and after baseline tests/live run:
  `4244808462B50B38DAD6B9D66DDE60A71E3BEFF0D7243FBD4649CFB29017A271`.
  It matches the merged-main protected baseline and remains equal after post-edit
  validation. Original-checkout `trades.json` and `trade_tool/streamlit_app.py`
  before/after hashes are equal; preserved-edit hashes are recorded in the
  [final evidence](docs/GATE_A_FINAL_DISPOSITION.md).
  This file is protected by `tools/automation/policy.json`; it must not change.
- Execution mode: **paper trading only**. No real-money execution path exists;
  `live=False` is used in every construction site.

## Issue #141 Yahoo Finance delivery (merged PR #142)

- Optional direct dependency pin: `requirements-yahoo.txt` contains only
  `yfinance==1.7.0`; installed successfully in the project-local Windows venv.
- `YahooFinanceProvider` supports EQUITY/XIST/1d and SPLIT_ADJUSTED only,
  maps `<symbol>.IS` with native venue `IST`, rejects unsupported requests
  before provider calls, and returns an exact normalized tail (limits 1..5000).
  `Close` is used with `auto_adjust=False`; dividend-inclusive `Adj Close` is not.
- Lazy optional import and injected ticker factory support offline operation.
  Known rate-limit, missing-data, transport, and decoding failures are explicit;
  unknown programming errors propagate. A module-level re-entrant lock protects
  temporary exception visibility settings, restored on every exit.
- Explicit `xist_equity_provider="YAHOO_FINANCE"` composes exactly CCXT + Yahoo,
  rejects Twelve Data keys/sessions, routes only XIST equities, and preserves
  crypto routing. `None` preserves existing composition; explicit `TWELVE_DATA`
  requires a nonblank key. There is no provider fallback. Yahoo equity search
  returns no results because search is unsupported.
- This is composition and smoke support only; existing CLI/Streamlit callers,
  execution, deterministic controls, and persistence are unchanged.
- The live representative smoke passed for all three approved instruments.
  Gate A's bounded representative disposition was accepted through merged PR #143;
  #132 is closed and #133 is in progress with the #144 foundation slice.
- #141 is closed and PR #142 was human-merged. Unofficial-client/no-SLA/
  personal-research assumptions accepted on #136 and conservative session-calendar
  limits remain. #136 is still open administratively; this work does not close it.
- No architecture conflict. Historical provider inventories in ARCHITECTURE.md
  and BUGS.md's runtime-dependency note predate this addition; those excluded
  files remain unchanged. This checkpoint records the current scope.

## Application behavior vs foundation

### Current user-visible application behavior

- The legacy hard-coded Binance crypto panel and the CLI's crypto modes remain
  through the Binance-oriented ccxt path: `DataFetcher("binance")` /
  `CcxtCryptoProvider`, routed via `MarketDataService` with
  `DEFAULT_ROUTE_POLICY` (only the `CCXT_BINANCE` provider is registered).
  Timeframes `15m/1h/4h/1d`. Financial Phase 1 signals apply on `1h` only; the other
  timeframes open no new positions, and since M2-4 (#202) the `1h` signals open none either. The
  dashboard shows the BTC regime, ADX, EMA200 and the 20-candle levels. Shared-cash paper
  portfolio persisted in `trades.json`.
  **Multi-market daily analysis (no execution)** section (Phase 2A8C):
  * explicit **EQUITY search** for supported XIST/XNAS/XNYS results
    (`MarketDataService.search_instruments`, EQUITY only, limit 25);
  * explicit **Analyze selected result (daily)** for exactly one current
    search result (Phase 2A9A): selection and labels use the exact returned
    venue-qualified canonical ID, and `run_instrument_scan` receives the
    returned `Instrument`, `Timeframe("1d")`, default history limit, current
    `StrategyConfig`, and composed service. The result/error is cached in
    Streamlit session state for reruns and invalidated by a new explicit
    search; this path never adds to or mutates `watchlist.json` and remains
    available when that watchlist is empty or corrupt;
  * a **canonical-ID watchlist** persisted through `WatchlistStore`
    (`watchlist.json`, never `trades.json`, bounded at 100 entries, stored
    order preserved, corrupt files fail closed without rewrite);
  * an explicit, session-local **scan universe** containing only resolvable
    EQUITY watchlist IDs on XIST/XNAS/XNYS, defaulting to all eligible IDs and
    keeping same-symbol venues distinct. The selection is never persisted; changes
    mark prior results stale without fetching, and watchlist mutations safely
    reset the selector and cached watchlist analysis;
  * an explicit **Run daily analysis** action that filters the selected exact
    IDs back into persisted watchlist order and scans them via
    `run_instrument_scan` with `Timeframe("1d")`, the default history limit,
    and the current `StrategyConfig`. Summary table (canonical ID, symbol,
    venue, latest close, RSI, MACD, signal) plus a chart selection keyed by
    canonical ID;
  * enabled by an **environment-supplied `TWELVE_DATA_API_KEY`**; without it
    the section shows a disabled/info state and the legacy crypto panel
    remains fully usable.
- The equity section is analysis-only by construction: it never calls
  `gather_sentiment`, `evaluate_and_trade_all`, or `TradeExecutor`, and never
  writes `trades.json`.
- The Streamlit analyst report now offers exactly four truthful scopes:
  **This session**, **Today (UTC)** (default), **Date range**, and **Full
  history**. Bounded reports use aware-UTC half-open windows and historical
  snapshots hide closes at/after the report boundary. On-screen rows and
  downloaded Markdown/CSV share one scoped report result; their headings or
  metadata identify the selected scope and UTC window. The CLI's legacy
  `--report` compatibility path intentionally retains its all-history output.
- Not available anywhere at this checkpoint: equity execution, equity
  sentiment, intraday equities, ETF/INDEX selection, IPO-calendar coverage,
  and real-money trading (execution remains paper trading only).
- The CLI now has explicit one-shot equity discovery, analysis, and watchlist modes:
  * `--equity-search QUERY` (Phase 2A10A): requires a nonblank environment-supplied
    `TWELVE_DATA_API_KEY`, composes the application market-data service,
    searches EQUITY only with a global limit of 25, and prints exact canonical
    ID, symbol, venue, and display name in deterministic order.
  * `--equity-analyze CANONICAL_ID` (Phase 2A10B): requires a nonblank
    environment-supplied `TWELVE_DATA_API_KEY`, or `--equity-provider yahoo` for
    XIST without a key (#195), resolves the exact supplied
    canonical spelling through `instrument_from_canonical_id`, validates that
    it is AssetClass.EQUITY on XIST/XNAS/XNYS, runs one-shot `run_instrument_scan`
    with `Timeframe("1d")`, and prints a concise venue-qualified summary
    (Canonical ID, Symbol, Venue, Latest Close, RSI, MACD state, Signal).
  * `--equity-watchlist-list` (Phase 2A10C): prints the saved canonical equity
    watchlist IDs in stored user order from `WatchlistStore` (`watchlist.json`).
  * `--equity-watchlist-add CANONICAL_ID` (Phase 2A10C): resolves the exact
    canonical spelling, validates AssetClass.EQUITY on XIST/XNAS/XNYS, and adds
    it to `WatchlistStore` (fails closed on duplicates or capacity overflow).
  * `--equity-watchlist-remove CANONICAL_ID` (Phase 2A10C): removes a canonical ID
    from `WatchlistStore` (fails closed if not found).
  * `--equity-watchlist-scan` (Phase 2A10D): requires a nonblank environment-supplied
    `TWELVE_DATA_API_KEY`, or `--equity-provider yahoo` for XIST (#195),
    loads `WatchlistStore`, resolves stored canonical equity
    IDs, runs `run_instrument_scan` with `Timeframe("1d")`, and prints a venue-qualified
    summary table for all watchlist instruments with per-item error isolation.
  * All equity modes reject combinations with legacy modes, non-default legacy
    options, or each other through argparse-style errors, and sanitize the API key
    when applicable. All exit before configuration, execution, sentiment,
    scanning, reporting, or trade persistence construction. The legacy CLI
    crypto scan/report/reset behavior is unchanged.

### Implemented foundation and current wiring

- Canonical instrument domain: `trade_tool/instruments.py` (Instrument, AssetClass,
  MarketType, Timeframe, ProviderInstrument, VenueSessionInfo, InstrumentSearchResult,
  AdjustmentPolicy).
- Market-data provider contract: `trade_tool/market_data/provider.py`
  (MarketDataProvider Protocol, MarketDataResult, ProviderCapabilities, DataFreshness,
  typed error hierarchy).
- CCXT/Binance adapter: `trade_tool/market_data/providers/ccxt_crypto.py`
  (legacy `DataFetcher` plus `CcxtCryptoProvider`).
- Deterministic routing and service: `trade_tool/market_data/service.py`
  (`RoutePolicy`, `RouteRule`, `MarketDataService`, `DEFAULT_ROUTE_POLICY`).
- Deterministic service-level instrument search (Phase 2A7A):
  `MarketDataService.search_instruments` — capability-gated delegation to
  registered providers with per-result validation, exact-mapping
  deduplication, deterministic ordering, and a single global limit.
  Wired into the Streamlit equity section (2A8C) and the explicit CLI equity
  discovery path (2A10A); not exposed through the legacy crypto panel.
- Canonical-ID watchlist persistence (Phase 2A7B): `trade_tool/watchlists.py`
  (`WatchlistStore` — explicit `load`/`save`/`add`/`remove` operations; opaque
  canonical-ID strings in a versioned `{"version": 1, "canonical_ids": [...]}`
  JSON store, default file `watchlist.json`, never `trades.json`; bounded at
  100 entries; preserves user order; atomic same-directory temp-file save with
  `os.replace`; immutable tuple snapshots; fails closed on corrupt,
  invalid-UTF-8, or unsupported data and on duplicate JSON object keys;
  `save` accepts only explicit ordered `list`/`tuple` input). Wired into the
  Streamlit equity section (2A8C) and the CLI list/add/remove modes (2A10C).
- Canonical Instrument analysis scan (Phase 2A7C): `run_instrument_scan` in
  `trade_tool/pipeline.py` — bounded (1..100), duplicate-free canonical-ID
  scan through `MarketDataService`, explicit adjustment policy per asset
  class (CRYPTO → `RAW`, EQUITY → `SPLIT_ADJUSTED`; ETF/INDEX get a
  deterministic per-instrument error without fetching), results/errors keyed
  by `canonical_id`, per-instrument `MarketDataError` isolation with
  fail-fast on programming errors; analysis-only (no execution, sentiment,
  or persistence). Used by the Streamlit equity section (2A8C), the CLI's
  one-instrument equity analysis (2A10B), watchlist daily scan (2A10D), and
  unified analysis-only daily scan.
- Centralized fail-closed canonical-ID resolution (Phase 2A8A):
  `instrument_from_canonical_id` in `trade_tool/instruments.py` — the single
  conversion boundary from persisted canonical IDs to runtime `Instrument`
  objects. Accepts only the exact canonical spellings
  (`CRYPTO:<VENUE>:SPOT|PERPETUAL:<BASE>-<QUOTE>`, `EQUITY`/`ETF`/`INDEX`
  `<VENUE>:<SYMBOL>`); rejects non-strings (including bool), wrong segment
  counts, blank segments, unknown asset/market types, non-canonical case,
  invalid venue/symbol spellings and malformed base/quote pairs with
  `ValueError`; no trimming, uppercasing or repair; constructs through the
  existing factories with a final `resolved.canonical_id == canonical_id`
  round-trip assertion; identity-only output (display name, timezone and
  provider facts stay at factory defaults until provider enrichment). Used
  by the Streamlit equity section (2A8C) to resolve persisted watchlist
  IDs; unresolved IDs are reported and skipped, never removed or rewritten.
- Deterministic application market-data composition (Phase 2A8B):
  `build_application_market_data_service` in
  `trade_tool/market_data/bootstrap.py` — the single application composition
  factory for market-data providers and routing. Binance crypto
  (`CCXT_BINANCE`) is always registered (public data, no paid key); Twelve
  Data daily equities (`TWELVE_DATA`) are added only when the caller
  supplies a non-empty, non-whitespace API key (missing/blank key yields a
  valid crypto-only service, no error raised). Explicit fail-closed route
  policy: CRYPTO+BINANCE → `CCXT_BINANCE`; EQUITY on XIST/XNAS/XNYS →
  `TWELVE_DATA` when configured; no default provider and no cross-market
  fallback (unrouted instruments raise `InstrumentNotFoundError` before any
  provider call). No environment lookup, logging, disk write, global
  singleton, or secret persistence — the caller supplies the key, and the
  key is never exposed through repr, exceptions, or returned metadata.
  `DEFAULT_ROUTE_POLICY` and the legacy crypto path are unchanged; the
  factory is used by the Streamlit equity section (2A8C), CLI equity discovery,
  direct-analysis and watchlist-scan modes (2A10A, 2A10B, 2A10D), and the unified
  daily scan; each applicable caller reads the key from `os.environ` at its
  application boundary only. Local watchlist list/add/remove operations (2A10C) do
  not compose a provider or fetch market data.
- Streamlit multi-market equity slice (Phase 2A8C): the first user-visible
  multi-market section in `trade_tool/streamlit_app.py` — explicit equity
  search through `MarketDataService.search_instruments` (EQUITY, limit 25),
  canonical-ID watchlist add/remove via `WatchlistStore` (exact persisted
  IDs, order preserved, duplicate/capacity/corrupt-data failures visible
  and fail closed), resolution of stored IDs via
  `instrument_from_canonical_id` (unresolvable IDs reported and skipped,
  never removed or rewritten), and explicit daily analysis via
  `run_instrument_scan` with `Timeframe("1d")`. Per-item failure isolation
  preserved; chart selection keyed by canonical ID so duplicate display
  symbols across venues stay unambiguous. Analysis-only: no sentiment, no
  execution, no `trades.json` writes; the legacy Binance crypto radar,
  sentiment, paper-trading behavior, and hard-coded symbols are unchanged.
- Direct searched-equity daily analysis (Phase 2A9A, issue #62): the Streamlit
  search results expose a separate canonical-ID-keyed selector and explicit
  action for one result without watchlist persistence. The exact returned
  `Instrument` is scanned once through the existing analysis-only pipeline;
  a venue-qualified one-row summary and daily-close chart or visible
  per-instrument error are cached in session state. New searches invalidate
  that cache and stale selector state; unrelated reruns do not refetch.
  Empty/corrupt watchlists do not block this path and are never repaired or
  rewritten by it. Same-symbol XNAS/XNYS results remain unambiguous.
- Bounded Streamlit equity scan universe (Phase 2A9B, issue #64): the persisted
  watchlist remains the ordered monitoring list, while a separate multiselect
  chooses the bounded set for the next explicit request from resolvable exact
  EQUITY canonical IDs on XIST/XNAS/XNYS only. It defaults to all eligible
  entries, restores
  persisted order before `run_instrument_scan`, disables an empty request,
  never fetches on ordinary reruns or selection changes, and marks prior
  results stale until an explicit rerun. Unresolvable entries remain visible
  and untouched in `watchlist.json`; the selector and result cache are safely
  reset after explicit watchlist mutation. The direct issue #62 path remains
  independent.
- 24/7 timing/freshness utilities: `trade_tool/market_data/timing.py`; conservative
  equity session metadata: `trade_tool/market_data/sessions.py`.
- Twelve Data daily equity adapter: `trade_tool/market_data/providers/twelve_data.py`.
- Offline characterization through Phase 2A6B:
  `tests/test_multi_market_characterization.py` (2A6A) and
  `tests/test_multi_market_discovery_characterization.py` (2A6B).
- Automation V2.2 unattended queue: `tools/automation/` (optional estimated-USD
  caps, stale-queue revalidation, background-agent wait handling,
  all-terminal-outcome reporting).

## Current providers and capability boundaries

| Provider | Asset classes | Venues | Timeframes | Adjustment | Search | Notes |
|----------|---------------|--------|------------|------------|--------|-------|
| `CCXT_BINANCE` (CcxtCryptoProvider) | CRYPTO only | BINANCE (SPOT) | `15m`, `1h`, `4h`, `1d` | `RAW` only | Not supported | Intraday-capable; wraps legacy `DataFetcher`; used by the legacy CLI/Streamlit crypto paths |
| `TWELVE_DATA` (TwelveDataProvider) | EQUITY only | XIST, XNAS, XNYS | `1d` only | `RAW` and `SPLIT_ADJUSTED` mapped; `TOTAL_RETURN` unsupported (explicit error) | Supported inside the adapter; delegated through `MarketDataService.search_instruments` | Daily/EOD only; offline-first (injected HTTP session, no live validation in CI). `DEFAULT_ROUTE_POLICY` is unchanged and has no equity route (equity instruments through the default service still raise `InstrumentNotFoundError`); the Streamlit equity section and explicit CLI equity-search mode compose their services via `build_application_market_data_service` (2A8B), which registers `TWELVE_DATA` when a non-blank `TWELVE_DATA_API_KEY` is supplied |
| `YAHOO_FINANCE` (YahooFinanceProvider) | EQUITY only | XIST | `1d` only | `SPLIT_ADJUSTED` only | Unsupported; service equity search returns empty | Explicit opt-in (`--equity-provider yahoo` on the command line, #195), keyless, max 5000 candles, no fallback; representative live smoke passed and bounded Gate A disposition accepted |

The Twelve Data adapter capability reaches the application through the Streamlit equity
section (2A8C), which can select and scan equities, and through the CLI's
explicit discovery-only equity search (2A10A), one-instrument daily analysis
(2A10B), watchlist management (2A10C), and multi-instrument watchlist daily
scanning (2A10D).

## Truthful limitations (verified at this checkpoint)

- Paper positions are managed only while the app runs (CLI scan, `--loop` or the dashboard). A
  stop reached while it was off is booked at the next 1H cycle. New positions are off (#202).
- The crypto scan fetches its symbols one after another. On 2026-12-25 connections to
  `api.binance.com` timed out and the dashboard waited more than 55 s; a later run of the
  same code finished in 31 s.
- Twelve Data adapter is daily (`1d`) only; Twelve Data's current
  zero-cost/free-validation access for XIST is treated as EOD/daily.
- Only the official XIST trial symbol (`THYAO`) was intended for free validation of the
  Twelve Data plan (Issue #8 decision record); no paid-plan assumptions belong here.
- Twelve Data maps `RAW` and `SPLIT_ADJUSTED`; Yahoo supports only
  `SPLIT_ADJUSTED`. Neither supports `TOTAL_RETURN`.
- XIST has a calendar of holidays, half days and exceptional closures, 2013 to 2027
  (`trade_tool/market_data/calendar.py`, #203), which nothing reads yet; XNAS and XNYS have none,
  and there is no general non-24/7 session-aware freshness/gap derivation. `sessions.py` provides
  conservative weekday templates, and the Gate A static daily diagnostic does not constitute an
  authoritative exchange calendar.
- The Streamlit equity section (2A8C plus direct lookup 2A9A and bounded scan
  universe 2A9B) is analysis-only
  and daily-only: EQUITY
  asset class only; venues XIST/XNAS/XNYS only (as returned/supported by
  Twelve Data); `1d` end-of-day candles only; explicit `TWELVE_DATA_API_KEY`
  environment variable required. No order execution, trade creation,
  sentiment fetch, intraday bars, ETF/INDEX selection, or IPO-calendar
  coverage. A searched result may be analyzed without persistence; watchlist
  state lives in `watchlist.json` (bounded at 100
  entries, stored order preserved; corrupt data fails closed without
  rewrite; individually unresolvable IDs are reported and skipped). The scan
  universe is session-only, defaults to all eligible XIST/XNAS/XNYS EQUITY
  watchlist IDs, and is never written to `watchlist.json`, `trades.json`, or
  another file. Resolvable out-of-scope asset classes or venues remain visible
  in the persisted watchlist but are non-selectable and never scanned.
- The CLI's legacy modes and the legacy crypto Streamlit panel still use the
  hard-coded crypto path (`run_scan` with `DEFAULT_ROUTE_POLICY`). Separate CLI
  modes provide equity search, one-instrument daily analysis, canonical-ID
  watchlist list/add/remove, watchlist daily scanning, and a bounded unified
  crypto+equity daily scan. Every equity/unified path remains analysis-only.
- `run_instrument_scan` performs analysis only: it never executes trades,
  gathers sentiment, or writes any persistence.
- No persistent data-result cache or provider rate-budget exists (the Streamlit
  equity section caches only the most recent search,
  direct-result analysis, and watchlist analysis in session state to prevent
  accidental rerun calls; direct results are invalidated on a new explicit
  search and watchlist analysis on watchlist mutation; nothing is persisted).
- Live-provider behavior is not covered by the offline CI suite; all provider tests
  use injected fakes.
- No secrets belong in repository files, logs, or reports; API keys travel only via
  request headers (`Authorization`) in the Twelve Data adapter and are read by
  Streamlit or the applicable CLI equity/unified modes from `os.environ` at their
  application composition boundaries. CLI provider errors redact the configured key
  before producing a visible non-success result.

## Historical delivery records

The phase-by-phase sections below preserve the evidence and scope statements recorded
when each slice was delivered. Forward-looking phrases such as "not done," "in
progress," or "outstanding" inside those older records describe their dated
checkpoint, not the current project state. The current checkpoint at the top of this
file and the current closeout/dependency section below are authoritative.

## Phase 2B1 — Indicator and signal correctness (issue #42)

Implemented by the `issue-42-phase-2b1-signal-correctness` branch (issue #42).
Scope is **indicator/signal correctness only** (ARCHITECTURE.md §17, 2B1):

- `TechnicalIndicators.rsi()` now produces the required zero-regime semantics
  after warm-up: pure uptrend (zero loss) → exactly 100.0, pure downtrend
  (zero gain) → exactly 0.0, flat prices (both zero) → 50.0; pre-warm-up rows
  stay at the neutral 50.0 and the output is NaN/inf-free. The Wilder EWM
  (`ewm(alpha=1/period, min_periods=period, adjust=False)`) and the public
  `rsi(df, period=14, column="close")` signature are unchanged.
- `TechnicalIndicators.sma_ready()` returns a boolean readiness series (True
  only once the rolling window holds `period` valid closes; NaN closes delay
  readiness; no look-ahead). `apply_all()` now emits an `sma_ready` column,
  and the numeric partial-window `sma()` remains unchanged for display.
- `SignalGenerator.generate()` fails closed on a missing or malformed
  `sma_ready` column and gates ONLY new `long_entry`/`short_entry` signals on
  readiness; `long_exit`/`short_exit` are never gated so an open position can
  always exit. `SignalGenerator.evaluate()`, `get_confirmed_row`,
  `get_live_row`, MACD crossover, RSI turning, sentiment, and execution
  semantics are unchanged.

Phase 2C (ranking) is **NOT done**. The rest of Phase 2B (2B3–2B6) remains
outstanding, as does the §17 2B1 item "measure change in candidate frequency"
(not in this issue's scope). `BUGS.md` D1/D2 are marked FIXED by this issue
with evidence.

## Phase 2B2 — Persistence correctness (issues #43 and #74)

Implemented across the `issue-43-phase-2b2-persistence-correctness` branch
(issue #43) and the `issue-74-phase-2b2-remainder` branch (issue #74). Scope is
**persistence correctness and debt only** (ARCHITECTURE.md §17 2B2):

- `TradeExecutor._load()` fails closed on a wrong top-level JSON shape:
  after parsing, the persisted state must be a JSON object before any
  `.get()`; a list, string, number, boolean, or null top level raises a
  classified `ValueError` that enters the existing backup-and-fresh-start
  path (best-effort backup of the original file, warning without
  state-content leakage, fresh paper portfolio, no unhandled exception).
  `ValueError` and `AttributeError` are caught so nested malformed shapes
  fail through the same path. The original corrupt file is never overwritten
  during load; a later explicit save keeps atomic `.tmp` + `os.replace` behavior.
- After loaded records are parsed, `_load()` restores both ID counters
  collision-free from active positions and the trade log. Missing counters
  infer `max(existing) + 1` (or 1); stale counters advance deterministically.
- `_load()` proactively removes any stale `.tmp` file left by an interrupted
  prior save before attempting to load state (BUGS.md P1).
- `_load()` creates corrupt backup filenames with aware-UTC microsecond precision
  (`%Y%m%d_%H%M%S_%f`) and automatic incrementing sequence suffixes (`_1`, `_2`,
  etc.) via `_generate_corrupt_backup_path`, guaranteeing that multiple corrupt
  loads within the same second or microsecond never collide or overwrite prior
  `.bak` files (BUGS.md P1).
- `_load()` simplifies dictionary retrieval of `last_processed_ts` to
  `state.get("last_processed_ts") or {}` (BUGS.md D9).
- Measured post-change baseline: focused persistence suite **49 tests passing**;
  full offline suite **1850 tests passing**. Protected `trades.json` retains
  the SHA-256 recorded above.
- `BUGS.md` B1, D10, D9, and P1 are marked FIXED with evidence.

Phase 2B is **in progress**: remaining Streamlit session-state/rerun semantics
(2B5A) and Phase 2B6 concurrent state safety remain outstanding.

## Phase 2B3 — Streamlit scan cache correctness (issue #44)

Implemented on the `issue-44-streamlit-scan-cache-config-key` branch
(issue #44). Scope is **Streamlit scan-cache config keying only** — the
"cache/config hashing" item of ARCHITECTURE.md §17 2B5 (Streamlit
correctness):

- `run_streamlit_app` in `trade_tool/streamlit_app.py` now passes the cached
  legacy `_scan` an immutable `ScanConfigKey` (module-level frozen dataclass)
  as a normally hashed `st.cache_data` argument, replacing the
  underscore-excluded `_cfg` parameter. The key contains exactly the seven
  `StrategyConfig` fields that affect the computed signal DataFrames
  (`rsi_period`, `rsi_oversold`, `rsi_overbought`, `macd_fast`, `macd_slow`,
  `macd_signal`, `sma_period`); the config evaluated by `run_scan` is derived
  from the key inside the cached call (`ScanConfigKey.to_config()`), and
  malformed values (wrong types, bools, NaN/inf) raise `ValueError` instead
  of being hashed. The key holds primitive values only — no API keys,
  services, or secrets.
- A signal-affecting configuration change now invalidates the 55s scan cache
  immediately; risk/execution-only and sentiment-only sidebar changes never
  trigger a refetch and still synchronize the live executor/analyzer exactly
  as before. The 55s TTL, spinner text, hard-coded crypto watchlist,
  timeframe default, paper execution, sentiment collection, and
  confirmed-candle semantics are unchanged; the 2A8C equity section is
  untouched.
- Measured baseline before this change (verified on the `issue-44` branch,
  project-local venv): full offline suite **1600 tests passing**;
  `trades.json` SHA-256 unchanged at
  `4244808462B50B38DAD6B9D66DDE60A71E3BEFF0D7243FBD4649CFB29017A271`.
- `BUGS.md` D4 is marked FIXED by this issue with evidence
  (`TestScanConfigKey` and `TestScanCacheKeying` in
  `tests/test_streamlit_app.py`).

Phase 2C (ranking) is **NOT done**. The rest of Phase 2B remains
outstanding: §17 2B5's other Streamlit items (session-state semantics beyond
the report-session boundary and rerun behavior) and §17 2B6 (concurrent state
safety). §17 2B5B data freshness is delivered by issue #50 / PR #59, §17
2B3 pipeline retry semantics is delivered by issue #48, and §17 2B4
reporting semantics by issue #49.

## Phase 2B3 — Pipeline retry semantics (issue #48)

Implemented on the `issue-48-retry-safe-candles` branch (issue #48). Scope is
**confirmed-candle pipeline retry semantics only** (ARCHITECTURE.md §17 2B3):

- `evaluate_and_trade_symbol` in `trade_tool/pipeline.py` now classifies each
  confirmed-candle outcome as TERMINAL or RETRYABLE via the pure module-level
  helper `_is_retryable(status, executed)`. Terminal outcomes — a successful
  LONG/SHORT entry, a successful signal exit, an SL/TP exit, a neutral signal
  with no position, a HOLD, and any unknown/unlisted state — set
  `last_processed_ts[symbol] = confirmed_ts` and persist it. Retryable
  outcomes — a sentiment-vetoed entry (action `NONE` with a
  `BLOCKED (SENTIMENT)` label) or a valid entry that returned no trade
  (blocked only by insufficient shared cash or the concurrent-position cap) —
  perform no timestamp write and no `_save()`, so the same closed candle can
  be retried once the blocking condition clears. A retry uses the latest
  executor portfolio/config and the latest supplied sentiment score; a
  successful retry creates at most one trade, and further calls on that
  candle are deduplicated by the existing per-candle check. The
  classification reads only the `status` dict and the `executed` trade
  record — the sentiment-threshold arithmetic itself is never duplicated in
  the pipeline.
- An SL/TP exit now also marks the current confirmed candle before returning,
  so the same candle cannot immediately re-open the symbol. The
  `confirmed_row`/`confirmed_ts` computation moved above the SL/TP check; the
  dedup short-circuit stays after it, so SL/TP always fires on the live
  price regardless of dedup. Live-row SL/TP pricing and confirmed-candle
  anti-repaint behavior are unchanged.
- Unexpected exceptions propagate out of `evaluate_and_trade_symbol` without
  marking the candle processed, and symbols omitted from a scan (market-data
  failure) never mutate their stored timestamp. `evaluate_and_trade_all`
  behavior is unchanged.
- No strategy, indicator, threshold, provider, execution-contract, entry/exit
  economics, or storage change: the scope was the four files
  `trade_tool/pipeline.py`, `tests/test_pipeline.py`, `BUGS.md`, and
  `PROJECT_STATUS.md`.
- `BUGS.md` D3 is marked FIXED by this issue with evidence (the reworked
  `TestLastProcessedTs` retry tests and the new `TestRetrySafety` suite in
  `tests/test_pipeline.py`).

Phase 2C (ranking) is **NOT done**. The rest of Phase 2B remains
outstanding: the 2B5 Streamlit remainder (session-state/rerun semantics) and
2B6 (concurrent state safety). Phase 2B is not claimed complete.

## Phase 2B4 — Reporting semantics (issue #49)

Implemented on the `issue-49-report-scopes` branch (issue #49). Scope is
**reporting semantics only** (ARCHITECTURE.md §17 2B4):

- `trade_tool.reporting.ReportScope` defines exactly `SESSION`, `UTC_DAY`,
  `DATE_RANGE`, and `FULL_HISTORY`; the pure `generate_report` entry point
  owns their shared position-pairing and filtering behavior. Every reportable
  persisted timestamp is validated and normalized to aware UTC; bounded
  scopes apply half-open `[start, end)` overlap semantics. Invalid
  scope/boundary combinations, naive boundaries, naive or malformed trade
  timestamps, and `start >= end` raise clear `ValueError` exceptions.
- Historical snapshots retain the actual entry instant, include positions
  overlapping the window, and render a close at/after the exclusive end as
  OPEN without future exit price, reason, P/L, or post-mortem leakage.
  LONG/SHORT pairing remains deterministic by unique `position_id`.
  `generate_eod_report` is a narrow `FULL_HISTORY` compatibility wrapper, so
  valid legacy all-history rows and CLI behavior remain unchanged.
- Streamlit stores an aware-UTC `report_session_started_at` before first-run
  scan/trading work and reuses it across reruns. Its selector defaults to
  Today (UTC); inclusive date controls are shown only for Date range and map
  to an exclusive next-midnight UTC end. Invalid inverted ranges are visible
  without crashing. The screen, Markdown, and metadata-aware CSV use the
  identical scoped rows and scope/window.
- Measured post-change baseline: focused reporting/Streamlit suite **156
  tests passing**; full offline suite **1697 tests passing**. Protected
  `trades.json` remains at the SHA-256 recorded above.
- `BUGS.md` D7 is marked FIXED with evidence from the scope/window,
  historical-snapshot, validation, export-parity, and Streamlit selector
  tests in `tests/test_eod_report.py` and `tests/test_streamlit_app.py`.

## Phase 2B5B — Streamlit crypto market-data freshness (issue #50)

Merged through PR #59 at `main@394ced6`. Scope is the legacy Streamlit crypto
radar's display-only freshness observability:

- The 55-second cached scan payload now carries an aware-UTC `fetched_at`
  created inside the cache-miss execution. Identical cache hits, including
  risk/allocation/sentiment-only reruns, preserve that exact timestamp and do
  not refetch. Existing signal-config, timeframe, watchlist, and limit keying
  still invalidates the cache; `ScanConfigKey`, spinner behavior, service
  hashing exclusion, provider construction, and secret handling are unchanged.
- The radar shows the scan fetch instant and cache age, plus each successful
  symbol's 24/7 crypto timeframe freshness state, normalized live/confirmed
  UTC candle timestamps, and live age. `15m`, `1h`, `4h`, and `1d` use a
  deterministic two-timeframe freshness boundary; stale, future, malformed,
  naive, empty, unsupported, or otherwise unsafe timing never silently
  becomes fresh. A mixed warning names only affected successful symbols;
  provider failures remain errors. The text explicitly describes observed
  candle timing rather than exchange/API health.
- Freshness is computed solely from the cached result and DataFrame indexes:
  no provider/service call was added. It never gates or alters signals,
  sentiment, paper trades, SL/TP, reports, exports, or auto-refresh.
- Measured post-change baseline: focused Streamlit suite **115 tests passing**;
  full offline suite **1711 tests passing**. Protected `trades.json` retains
  the SHA-256 recorded above.

## Phase 2B6 — Concurrent state safety (issue #76)

Implemented on the `issue-76-phase-2b6-concurrent-safety` branch (issue #76).
Scope is **concurrent state safety and atomic persistence only** (ARCHITECTURE.md §17 2B6):

- `TradeExecutor` wraps mutating portfolio actions (`open_position`,
  `close_position`, `reset`) with an atomic cross-platform `FileLock`
  (`storage_path.lock`) combined with thread synchronization locks.
- Under exclusive lock, `TradeExecutor` re-synchronizes its in-memory portfolio,
  cash balance, trade log, and ID counters with the latest on-disk state prior to
  validating cash/position capacity and executing trades, eliminating the
  last-writer-wins race between concurrent CLI processes and Streamlit web
  sessions without adding an external database (BUGS.md D8, P2).
- If cash or position capacity is exhausted upon reloading fresh state, the
  operation fails closed gracefully (returns `None` without mutating or saving).
- Measured post-change baseline: focused persistence suite **52 tests passing**;
  full offline suite **1853 tests passing**. Protected `trades.json` retains the
  exact SHA-256 recorded above.
- `BUGS.md` D8 and P2 are marked FIXED with evidence.

Phase 2B core and technical debt items are **completed**; remaining Streamlit
session-state/rerun hardening beyond the delivered report-session boundary and
freshness display remains available as roadmap refinements.

## Phase 2C1 — Deterministic Volatility and Volume Indicators (issue #78)

Implemented on the `issue-78-phase-2c1-volatility-volume-indicators` branch (issue #78).
Scope is **deterministic feature extraction only** (ARCHITECTURE.md §18):

- `TechnicalIndicators` implements pure, stateless volatility and volume features:
  * `true_range(df)` computing gap-aware True Range (`max(high - low, |high - prev_close|, |low - prev_close|)`).
  * `atr(df, period=14)` computing Wilder smoothed Average True Range (`alpha=1/period`, `min_periods=1`).
  * `atr_pct(df, period=14)` computing `(ATR / close) * 100.0`.
  * `volume_sma(df, period=20)` computing rolling volume mean.
  * `relative_volume(df, period=20)` computing `volume / vol_sma` with clean fallback (1.0) on zero/empty volume.
- Integrated into `apply_all(df, cfg)` to populate observational columns `atr`, `atr_pct`,
  `vol_sma20`, and `rvol` when input OHLCV columns exist.
- Signal generation and paper trade execution logic remain unchanged and fully backward compatible.

## Phase 2C2 — Trend and Market Structure Features (issue #80)

Implemented on the `issue-80-phase-2c2-trend-structure-features` branch (issue #80).
Scope is **deterministic trend, momentum, and structure feature extraction only** (ARCHITECTURE.md §18):

- `TechnicalIndicators` implements pure, stateless trend and structure features:
  * `ema(df, period)` computing Exponential Moving Averages (e.g. `ema20`, `ema50`).
  * `sma_slope(df, period=200, lookback=5)` measuring percentage slope of SMA without lookahead.
  * `returns(df, periods=1)` measuring percentage returns over `periods` bars.
  * `recent_high(df, window=20)` and `recent_low(df, window=20)` computing rolling extrema for support/resistance.
  * `dist_to_recent_high_pct` and `dist_to_recent_low_pct` computing percentage distance from close to support/resistance.
- Integrated into `apply_all(df, cfg)` to populate observational columns `ema20`, `ema50`,
  `sma200_slope`, `return_1d`, `recent_high_20`, `recent_low_20`, `dist_to_high_pct`,
  and `dist_to_low_pct`.
- Signal generation and paper trade execution logic remain unchanged and fully backward compatible.
- Measured post-change baseline: focused indicators suite **44 tests passing**;
  full offline suite **1863 tests passing**. Protected `trades.json` retains the
  exact SHA-256 recorded above.

## Phase 2C3 — Multi-Market Candidate Filtering and Ranking Engine (issues #82, #84, #86)

Implemented on `issue-82-phase-2c3-candidate-ranking-engine` (issue #82) and hardened
by `issue-84-phase-2c3-hardening` (issue #84) and `issue-86-phase-2c3-final-hardening` (issue #86).
Scope is **deterministic candidate filtering, directional ranking, and pipeline alignment only** (ARCHITECTURE.md §18):

- `trade_tool/scanner.py` implements pure, stateless candidate scoring and ranking:
  * `ScanCandidate`: immutable dataclass capturing canonical identity, snapshot indicators
    (including explicit `sma200`), timeframe-independent `return_1bar` (with `return_1d` alias),
    deterministic composite score, signal, and explanatory reason tags.
  * `ScannerCriteria`: dataclass defining pre-filter parameters (min RVOL, ATR% bounds,
    RSI bounds, directional trend alignment, signal filter).
  * `score_candidate(df, canonical_id, use_confirmed=True)`: maps real `SignalGenerator`
    output (`long_entry`, `short_entry`) into directional candidate signals (`BUY`, `SELL`, `NEUTRAL`),
    evaluates candle features using `get_confirmed_row(df)` by default to prevent live candle repainting,
    and calculates a directionally symmetric composite score (+30 signal, +25 volume surge,
    +20 directional trend, +15 directional RSI, +10 directional support/resistance proximity,
    +10 directional MACD histogram).
  * `filter_and_rank_candidates(scan_data, criteria, top_n=10, use_confirmed=True)`:
    validates strictly positive integer `top_n` (rejecting bools, floats, strings, and non-positive numbers),
    enforces exact directional trend alignment (`require_trend=True` demands `close > sma200 and sma200_slope > 0`
    for BUY, `close < sma200 and sma200_slope < 0` for SELL, and rejects NEUTRAL),
    filters scan DataFrames, and returns top-N candidates sorted deterministically.
- `TechnicalIndicators.apply_all()` adds timeframe-independent `return_1bar` alongside `return_1d`.
- Re-exported in `trade_tool/__init__.py`.
- Measured post-change baseline: focused scanner suite **27 tests passing**, focused indicators suite **44 tests passing**;
  full offline suite **1890 tests passing**. Protected `trades.json` retains the
  exact SHA-256 recorded above.

## Phase 2C4 — Candidate Ranking Streamlit and CLI Integration (issue #88)

Implemented on the `issue-88-phase-2c4-scanner-ui-cli-integration` branch (issue #88).
Scope is **presentation-layer candidate ranking display only** (ARCHITECTURE.md §18):

- `trade_tool/cli.py` (`_run_equity_watchlist_scan`):
  * Runs deterministic candidate ranking via `filter_and_rank_candidates(data, top_n=10, use_confirmed=True)`.
  * Renders a clean `=== Ranked Candidates (Top Setups) ===` console table displaying
    Rank, Canonical ID, Signal, Score, Close, RSI, RVOL, ATR%, and explanatory Reasons.
- `trade_tool/streamlit_app.py` (Multi-Market Daily Analysis section):
  * Renders the `🏆 Ranked Candidates (Top Setups)` table via `st.dataframe()`
    displaying Rank, Canonical ID, Symbol, Venue, Signal, Score, Close, RSI, RVOL, ATR%, and Reasons.
- Measured post-change baseline: focused CLI suite **148 tests passing**, focused Streamlit suite
  **135 tests passing**, focused scanner suite **27 tests passing**; full offline suite **1892 tests passing**.
  Protected `trades.json` retains the exact SHA-256 recorded above.

## Unified Daily Scan — Cross-Asset Crypto + Equity Candidate Ranking (issue #90)

Implemented on the `issue-90-unified-daily-scan` branch (issue #90).
Scope is **unified cross-asset daily candidate discovery and ranking only** (ARCHITECTURE.md §18):

- `trade_tool/pipeline.py`:
  * Adds `default_crypto_instruments()` converting default or configured crypto symbols into canonical `Instrument` objects (`CRYPTO:BINANCE:SPOT:<BASE>-<QUOTE>`).
- `trade_tool/cli.py` (`--unified-daily-scan`):
  * Composes bounded Binance crypto instruments and saved equity watchlist instruments into a single daily scan.
  * Routes multi-market instruments via `build_application_market_data_service()` with daily confirmed candles.
  * Isolates provider errors: unconfigured or failing Twelve Data API key notifies user and proceeds with crypto.
  * Outputs unified status and `=== Unified Ranked Candidates (Top Setups) ===` console table.
  * Strictly analysis-only: never calls `TradeExecutor` or writes `trades.json`.
- `trade_tool/streamlit_app.py` (Multi-Market & Unified Daily Analysis):
  * Adds `include_crypto` toggle allowing unified cross-asset scanning across crypto and saved equities.
  * Displays unified raw status table and `🏆 Ranked Candidates (Top Setups)` table with `Asset Class`, `Venue`, `Symbol`, `Signal`, `Score`, `Close`, `RSI`, `RVOL`, `ATR%`, and `Reasons`.
- Measured post-change baseline: focused scanner suite **30 tests passing**, focused CLI suite **151 tests passing**,
  focused Streamlit suite **136 tests passing**, focused indicators suite **44 tests passing**; full offline suite **1900 tests passing**.
  Protected `trades.json` retains the exact SHA-256 recorded above.

## Unified Daily Scan Hardening — Bounded Universe & Graceful Degradation (issue #92)

Implemented on the `issue-92-unified-daily-scan-hardening` branch (issue #92).
Hardening scope is **bounded universe enforcement, graceful degradation, and interface contract safety**:

- `trade_tool/pipeline.py`:
  * Adds `bound_scan_universe(primary_instruments, secondary_instruments, max_instruments=100)` strictly bounding combined request universes to the scanner's 100-instrument limit without mutating persisted `watchlist.json`.
- `trade_tool/cli.py`:
  * Added `_check_unified_conflicts` ensuring `--unified-daily-scan` rejects incompatible flags (`--equity-search`, `--equity-analyze`, `--equity-watchlist-*`, `--loop`, `--report`, `--reset`, `--no-sentiment`, non-1d `--timeframe`).
  * Enforces `bound_scan_universe` with truthful `NOTICE: unified scan limit is 100; N instrument(s) were excluded from this request.`
- `trade_tool/streamlit_app.py`:
  * Decoupled crypto daily analysis from Twelve Data API key: when `TWELVE_DATA_API_KEY` is not set, equity search is cleanly disabled while unified crypto-only daily analysis remains fully functional.
  * Updated section caption to truthful description of optional bounded Binance crypto + saved equities.
  * Enforces `bound_scan_universe` with user-facing warning notice.
- Phase 2C Completion Status: **Phase 2C current product scope is complete: bounded daily crypto+equity deterministic feature extraction, candidate filtering/ranking, and user-facing unified ranking are implemented.**
- Measured post-change baseline: focused scanner suite **34 tests passing**, focused CLI suite **160 tests passing**,
  focused Streamlit suite **139 tests passing**, focused indicators suite **44 tests passing**; full offline suite **1916 tests passing**.
  Protected `trades.json` retains the exact SHA-256 recorded above.

## Phase 2D1 — Risk Engine Foundation & Volatility Sizing (issue #94)

Implemented on the `issue-94-phase-2d1-risk-models-and-sizing` branch (issue #94).
Scope is **pure domain models, ATR-based stop sizing, and risk budget constraints** (ARCHITECTURE.md §19):

- `trade_tool/risk/models.py`:
  * `RiskDecision` enum: `ALLOW`, `REDUCE`, `BLOCK`.
  * `RiskReason` standard reason codes.
  * `StopLevels` value object: direction-aware stop loss, take profit, distances, percentages, R:R ratio, and clamp indicators.
  * `PositionSizingResult` value object: decision, amount, margin, stop levels, risk amount, risk percentage, and reasons.
- `trade_tool/risk/config.py`:
  * `RiskConfig` dataclass: `max_risk_per_trade_pct=1.0`, `atr_stop_multiplier=2.0`, `take_profit_risk_multiplier=2.0`, `min_stop_distance_pct=0.5`, `max_stop_distance_pct=10.0`, `min_risk_reward_ratio=1.5`.
- `trade_tool/risk/sizing.py`:
  * `calculate_atr_stop_levels(...)`: Computes direction-aware ATR stop loss and take profit, strictly clamping distance within `[min_stop_pct, max_stop_pct]`.
  * `calculate_risk_budget_sizing(...)`: Computes volatility-adjusted position size from portfolio cash and risk percentage. Emits `ALLOW`, `REDUCE` (when margin exceeds cash ceiling), or `BLOCK` (invalid/insufficient inputs or low R:R).
- `trade_tool/streamlit_app.py`:
  * Hides saved equity watchlist selection form when `TWELVE_DATA_API_KEY` is not set, preventing unresolvable equity tickers from entering keyless crypto scans.
- Measured post-change baseline: focused risk suite **33 tests passing**, focused scanner suite **34 tests passing**,
  focused CLI suite **160 tests passing**, focused Streamlit suite **139 tests passing**; full offline suite **1949 tests passing**.
  Protected `trades.json` retains the exact SHA-256 recorded above.

## Phase 2D2 — Portfolio Risk Constraints & Exposure Limits (issue #96)

Implemented on the `issue-96-phase-2d2-portfolio-risk-constraints` branch (issue #96).
Scope is **portfolio risk evaluation, daily loss protection, and multi-position exposure limits** (ARCHITECTURE.md §19):

- `trade_tool/risk/config.py`:
  * Added `max_daily_loss_pct=3.0`, `max_portfolio_risk_pct=6.0`, `max_gross_exposure_pct=100.0`, `max_directional_exposure_pct=75.0`.
- `trade_tool/risk/models.py`:
  * Added `PortfolioRiskState` value object.
  * Added reason codes: `BLOCK_DAILY_LOSS_EXCEEDED`, `BLOCK_MAX_PORTFOLIO_RISK_EXCEEDED`, `BLOCK_DIRECTIONAL_EXPOSURE_EXCEEDED`, `BLOCK_GROSS_EXPOSURE_EXCEEDED`, `REDUCED_BY_PORTFOLIO_RISK_CAP`, `REDUCED_BY_EXPOSURE_CAP`.
- `trade_tool/risk/portfolio.py`:
  * `evaluate_portfolio_risk_state(...)`: Evaluates mark-to-market equity, open risk, same-day realized+unrealized loss %, and directional/gross exposures across active positions.
  * `validate_new_position_risk(...)`: Enforces daily loss kill switch, gross exposure cap, portfolio open risk cap, and directional imbalance limit.
- Measured post-change baseline: focused risk suite **41 tests passing**, focused scanner suite **34 tests passing**,
  focused CLI suite **160 tests passing**, focused Streamlit suite **139 tests passing**; full offline suite **1957 tests passing**.
  Protected `trades.json` retains the exact SHA-256 recorded above.

## Phase 2D2 Hardening — Daily Loss Semantics, Exact Open Risk & Fail-Closed Contracts (issue #98)

Implemented on the `issue-98-phase-2d2-hardening` branch (issue #98).
Scope is **deterministic accounting consistency, exact open position stop risk, start-of-day baseline gating, and fail-closed validation** (ARCHITECTURE.md §19):

- `trade_tool/risk/config.py`:
  * Added construction-time fail-closed validation on all `RiskConfig` fields (rejects negative, NaN, infinite, bool, and invalid min/max bounds with `ValueError`).
- `trade_tool/risk/models.py`:
  * Added `OpenPositionRiskInput` explicit value object for active position risk metadata.
  * Added authoritative `side` field to `PositionSizingResult`.
  * Added truthful fields to `PortfolioRiskState` (`valuation_complete`, `open_risk_complete`, `daily_loss_available`, `current_unrealized_pnl`, `daily_pnl`, `missing_price_symbols`, `missing_risk_symbols`).
  * Added reason codes: `BLOCK_DAILY_BASELINE_UNAVAILABLE`, `BLOCK_PORTFOLIO_VALUATION_INCOMPLETE`, `BLOCK_MISSING_OPEN_POSITION_RISK_DATA`, `BLOCK_SIDE_MISMATCH`.
- `trade_tool/risk/sizing.py`:
  * Calculated risk budget from `portfolio_equity` (`portfolio_equity * max_risk_per_trade_pct`), while enforcing `available_cash` and `max_allocation` as separate margin ceilings.
  * Stored authoritative `side` in `PositionSizingResult` and validated input domains fail-closed.
- `trade_tool/risk/portfolio.py`:
  * Total equity strictly matches `Portfolio.total_value()` accounting semantics (including 0-flooring for non-leveraged paper margin).
  * True daily loss calculated from start-of-day equity delta ($Equity_{current} - Equity_{start} - Flows$) without double counting realized PnL.
  * Exact open risk calculated from active position stop levels (trailing stop in profit correctly yields 0 downside risk).
  * Evaluates multi-constraint sizing consistently under the most restrictive binding cap.
- Measured post-change baseline: focused risk suite **83 tests passing**, focused scanner suite **34 tests passing**,
  focused CLI suite **160 tests passing**, focused Streamlit suite **139 tests passing**; full offline suite **1999 tests passing**.
  Protected `trades.json` retains the exact SHA-256 recorded above.

## Phase 2D2 Final Integrity — Metadata Identity, Cash Revalidation & Strict Daily Flows (issue #100)

Implemented on the `issue-100-phase-2d2-final-integrity` branch (issue #100).
Scope is **metadata cross-checking, available-cash revalidation, take-profit geometry consistency, and numeric state integrity** (ARCHITECTURE.md §19):

- `trade_tool/risk/models.py`:
  * Added construction-time fail-closed validation on `OpenPositionRiskInput`, `StopLevels`, and `PortfolioRiskState`.
  * Added reason code: `BLOCK_INVALID_PORTFOLIO_RISK_STATE`.
- `trade_tool/risk/sizing.py`:
  * When SHORT take-profit hits `0.0`, recomputed actual achievable take-profit distance, percentage ($100\%$), and $R:R$ ($entry / stop\_distance$) consistently in `StopLevels`.
- `trade_tool/risk/portfolio.py`:
  * Enforced strict finite numerical validation on `net_external_cashflow_today` (rejects NaN, inf, bool, and str with deterministic `ValueError`).
  * Enforced exact identity and side match between `OpenPositionRiskInput` and active portfolio positions (`dict_key == risk_input.symbol == pos.symbol` and `risk_input.side == pos.position_side`). Rejects duplicates in lists with `ValueError`.
  * Revalidated current available cash in `validate_new_position_risk` before multi-cap constraint evaluation.
  * Added fail-closed `BLOCK_INVALID_PORTFOLIO_RISK_STATE` check at beginning of validator.
- Measured post-change baseline: focused risk suite **106 tests passing**, focused scanner suite **34 tests passing**,
  focused CLI suite **160 tests passing**, focused Streamlit suite **139 tests passing**; full offline suite **2022 tests passing**.
  Protected `trades.json` retains the exact SHA-256 recorded above.

## Phase 2D3 — Multi-Asset Sizing, Tick/Lot Precision & Minimum Notional (issue #102)

Implemented on the `issue-102-phase-2d3-precision-and-lot-sizing` branch (issue #102).
Scope is **asset-specific lot sizing, integer shares for equities, step size quantization, and minimum notional exchange filters** (ARCHITECTURE.md §19):

- `trade_tool/risk/config.py`:
  * Added `min_notional_crypto=10.0`, `min_notional_equity=1.0`, `default_crypto_step_size=0.0001`, `default_equity_step_size=1.0`.
- `trade_tool/risk/models.py`:
  * Added `AssetClass` enum (`CRYPTO`, `EQUITY`).
  * Added reason codes: `BLOCK_MIN_NOTIONAL`, `BLOCK_LOT_SIZE_ZERO`, `BLOCK_INVALID_ASSET_TYPE`, `REDUCED_BY_STEP_SIZE_ROUNDING`.
- `trade_tool/risk/precision.py`:
  * `infer_asset_class(symbol)`: Detects crypto pairs vs equities deterministically.
  * `quantize_amount_down(amount, step_size)`: Quantizes quantity down to the nearest multiple of step size.
  * `apply_asset_precision_and_limits(...)`: Enforces whole shares for equities (`step_size=1.0`), step size quantization for crypto, and minimum notional thresholds ($10.0$ USDT for crypto), recalculating margin and risk metrics consistently.
- Measured post-change baseline: focused risk suite **112 tests passing**, focused scanner suite **34 tests passing**,
  focused CLI suite **160 tests passing**, focused Streamlit suite **139 tests passing**; full offline suite **2028 tests passing**.
  Protected `trades.json` retains the exact SHA-256 recorded above.

## Phase 2D4 — Risk Engine Orchestrator & Execution Integration (issue #104)

Implemented on the `issue-104-phase-2d4-risk-engine-execution-integration` branch (issue #104).
Scope is **unified risk evaluation orchestrator, TradeExecutor gating, dynamic stop/take-profit tracking, and legacy data model tolerance** (ARCHITECTURE.md §19):

- `trade_tool/risk/engine.py`:
  * Created `RiskEngine`: orchestrates mark-to-market portfolio state evaluation, equity-based ATR risk budgeting, portfolio constraint validation, and multi-asset precision filtering in a single deterministic method `evaluate_entry(...)`.
- `trade_tool/models.py`:
  * Added optional dynamic risk fields (`stop_loss_price`, `take_profit_price`, `risk_pct`, `risk_decision`) to `PositionRecord` and `TradeRecord` with tolerant loaders.
- `trade_tool/execution.py`:
  * Updated `TradeExecutor.open_position(...)` to accept an optional `RiskEngine` instance and evaluate deterministic risk controls prior to opening positions.
  * Updated `TradeExecutor.check_stop_loss_take_profit(...)` to prioritize recorded dynamic ATR price stops/take-profit targets before percentage-based fallback.
- Measured post-change baseline: focused risk suite **115 tests passing**, focused execution suite **37 tests passing**, focused scanner suite **34 tests passing**,
  focused CLI suite **160 tests passing**, focused Streamlit suite **139 tests passing**; full offline suite **2034 tests passing**.
  Protected `trades.json` retains the exact SHA-256 recorded above.

The statements above describe the issue #104 delivery checkpoint. Subsequent merged
work closed Phase 2D through issue #114 / PR #115 and Phase 2E through issue #128 /
PR #129. Phase 2B's named core/correctness slices and the current Phase 2C product
scope are complete; this does not blanket-close the separately noted Phase 2B roadmap
refinements or original Phase 2A deferrals. Older forward-looking notes in this
historical section are not current backlog declarations.

## Current Phase 2D / 2E closeout and next dependency

- Phase 2D is final-closed. The deterministic risk path includes ATR-based sizing,
  portfolio constraints, multi-asset precision, and runtime execution gating. Recorded
  dynamic ATR stop-loss/take-profit prices are authoritative; fixed percentages remain
  only the compatibility fallback when a legacy position lacks dynamic targets.
- Phase 2E is final-closed. `DecisionReplaySnapshot` captures the deterministic inputs
  at the planning boundary and reproduces the pre-execution `planned_plan`. Runtime
  execution reconciliation produces `final_plan`. The snapshot, planned plan, and
  final plan live together in `DecisionCycleAudit` and are persisted through the
  separate `DecisionAuditStore` decision-audit path, never in `trades.json`.
- Phase 2E planning replay is not Phase 4's candle-by-candle historical strategy/AI
  evaluation. It proves deterministic reproduction of a captured planning boundary;
  it does not claim general historical-market replay or immutable external history.
- The current application exposes CLI equity search, one-instrument analysis,
  watchlist management and watchlist scanning, plus a bounded unified crypto+equity
  daily scan. Streamlit exposes multi-market search/watchlist/daily analysis and
  unified analysis-only ranking. These paths do not execute equity trades.
- Original Phase 2A deferrals remain: no intraday equities and no ETF/INDEX application support; an
  XIST calendar exists as data (#203) but the diagnostics do not use it, and XNAS and XNYS have none.
  The static weekday/session diagnostic used by Gate A is conservative daily diagnostics, not an
  authoritative exchange calendar.
- Merged #141 / PR #142 delivers the Yahoo adapter; #132 representative smoke is
  PASS. The [final disposition](docs/GATE_A_FINAL_DISPOSITION.md) was accepted,
  PR #143 merged and #132 closed on 2026-09-28. Gate A is cleared for that bounded
  scope; Phase 3A is complete (#133): #144's offline foundation, the shadow service (#147), its
  audit store (#199) and the loop of the command line (#206). It has no vendor adapter.
  #136 was closed on
  2026-12-25 because its provider decision is delivered.

## Codex repository-native planning and execution

**Not in use since 2026-12-20.** This section records how the Codex workflow worked. Current
work follows [ARCHITECTURE.md §34](ARCHITECTURE.md#34-development-workflow).

Repository-native Codex operation is separate from the legacy
`tools/automation/**` runner:

- Issue #53 / PR #54 added `/work-issue` plus read-only implementation review.
- Issue #55 / PR #56 added `/plan-project` with independent
  `trading-plan-reviewer` review and optional bounded issue publication.
- Issue #57 / PR #58 added exact-SHA gated routine merge authority and
  `/run-project [--max-issues 1|2|3]` with the read-only
  `trading-merge-guardian`.
- Issue #50 / PR #59 provided the first real routine proof: the runner
  implemented, validated, reviewed, remotely gated, and merged a product
  issue while preserving the protected `trades.json` hash.
- Issue #60 removes the stale completed-#50 special cases and makes project
  advancement state-driven. After every verified merge `/run-project` must
  perform a mandatory progress checkpoint: re-read current `main`, reconcile
  `PROJECT_STATUS.md`, determine current-phase completion and the next
  dependency, then either select an eligible issue or invoke the reviewed
  planner to publish a bounded replacement queue when capacity remains.
- Phase transitions are evidence-gated: planning stays inside the current
  phase until merged evidence proves it complete. The planner may choose
  reversible implementation details inside an approved contract, but must
  stop for architecture/product decisions, real-money scope, secrets/auth,
  dependencies, protected data, irreversible migration/deletion, provider
  commercial assumptions, or other mandatory-human boundaries.
- Every newly planned implementation issue must include `PROJECT_STATUS.md`
  in its allowed files and update it with delivered behavior, the measured
  post-change test baseline, remaining current-phase scope, and the next
  dependency or verified phase-completion state.
- Execution remains strictly sequential: one issue, branch, PR, reviewer
  cycle, exact-SHA merge-guardian decision, merge, and progress checkpoint at
  a time. The runner must stop instead of repeating a no-progress state,
  creating duplicate issues, or manufacturing work.
- Routine work can merge only through `/work-issue <N> --publish-draft
  --merge-if-clean` or bounded `/run-project` authorization with every
  deterministic and independent-review gate satisfied. Auto-merge remains
  forbidden. Mandatory-human work stays as a draft `READY_FOR_HUMAN` PR.

Historical pre-merge checkpoint for issue #60: because that change affected protected
workflow instructions/agent behavior, its PR had to remain draft `READY_FOR_HUMAN`
for final human validation rather than use the Codex routine merge path. Its inherited
baseline was 1711 tests passing from `main@394ced6`. That checkpoint was satisfied and
PR #61 subsequently merged; these requirements are not pending current work.

## Automation V2 operating summary

**Not in use since 2026-12-20.** Kept for reference; the rules apply again only if the
maintainer turns the queue back on.

The repository contains a bounded unattended issue-to-PR queue — see
[`tools/automation/README.md`](tools/automation/README.md) for full mechanics.
Automation V2.1 is merged (PR #23: Pro-only model pin, bounded spend per run,
optional shutdown). Automation V2.2 (issue #38) is merged as of PR #39
(`62c9629`, merged 2026-08-16). It refined the workflow mechanics — no
trading behavior, architectural authority, or provider behavior changed:

- Optional estimated-USD caps (implemented): `max_budget_usd` and
  `total_run_budget_usd` each accept `null` (= unlimited by the orchestrator)
  independently, and no `--max-budget-usd` is passed to Claude when no
  effective per-call cap exists. Reported `total_cost_usd` is always parsed,
  validated, persisted, and reported as telemetry — list-price estimation,
  **not** provider invoice certainty — even with no caps configured.
  Execution remains bounded regardless of caps: the wall-clock timeout, max
  turns, max issues per run, API balance, pause controls, and the
  reviewer/deterministic merge gates all stay active; "unlimited by the
  orchestrator" never means unlimited execution.
- Stale-queue race protection (implemented): the selected issue's exact state
  is re-fetched immediately before the Claude invocation; a closed or
  de-labelled issue is skipped without BLOCKED and excluded from the rest of
  that run.
- Background-agent wait handling (implemented): every owned `claude -p`
  child sets `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0` so a Claude
  background-agent wait cannot extend the run past the authoritative
  `claude_timeout_seconds`.
- Terminal reports (implemented): every terminal outcome (MERGED,
  READY_FOR_HUMAN, BLOCKED, and clean no-work completions) writes a fresh
  redacted `report-<run_id>-<nn>.md` with unique naming; a BLOCKED report
  includes the run id, the selected issue (when any), the stage, the exact
  redacted block reason, validation evidence, and Claude
  session/exit/turn/cost telemetry when available.

Standing automation properties (unchanged):

- Only issues labelled `automation-ready` are selected, lowest-numbered first.
- Work is bounded: `max_issues_per_run = 3`, stops when the queue is empty or paused.
- Fail-closed by design: dirty tree, missing tools, ambiguous state, or any validation
  failure → `BLOCKED`, never a partial approval. Exit code 0 alone is never
  completion.
- Mandatory gates: built-in `trading-reviewer` `APPROVE`, full pytest suite,
  `compileall`, `trades.json` SHA-256 vs the protected hash, and an unchanged head SHA
  immediately before merge.
- Protected paths (`.github/**`, `.claude/**`, `CLAUDE.md`, `ARCHITECTURE.md`,
  `requirements*.txt`, `requirements*.in`, `pyproject.toml`, `Pipfile*`, `poetry.lock`,
  `uv.lock`, `tools/automation/**`) are never auto-merged.
- Automation changes workflow mechanics only; it never changes architectural authority
  or trading semantics.

## Protected-path PRs require human review

Any PR touching a protected path (including `ARCHITECTURE.md`, repository
workflow instructions, or agent behavior covered by an issue's mandatory
human-stop contract) needs the maintainer's decision before it is merged. The
implementation chat leaves it as a draft PR. A merge that the maintainer asks for
directly is that decision.

## Update protocol for future phase/architecture PRs

When an implementation, phase, or architecture PR is merged, update this file in the same PR:

1. Bump the checkpoint date and base commit to the new `main` HEAD or record the
   merge-candidate base truthfully while the PR is still open.
2. Update the measured test baseline and re-verify the protected `trades.json` hash.
3. Record the behavior actually delivered by the issue and move completed slices
   from "outstanding" only when merged evidence supports it.
4. State the remaining current-phase scope and the next dependency, or record the
   evidence that the current phase is complete and the next phase is permitted.
5. Update provider capability boundaries and truthful limitations when applicable.
6. Record any roadmap/design deviation in `PHASE_2A0_DESIGN.md` when its contract
   requires an amendment; do not silently invent an architecture decision.
7. Run the validation that the [testing policy](AGENTS.md#testing-policy) requires and
   confirm only intended files changed.
8. If the PR is classified mandatory-human by its issue/architecture rules, keep it a
   draft until the maintainer decides.
