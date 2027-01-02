# Project Status — Operational Checkpoint

**Dated:** 2027-01-02
**Reviewed merged base:** `main` at `11ac06b` (merged 2027-01-02; lira and dollars kept apart in the panel).
**Evidence used:** current code and tests, merged history through PR #319, GitHub issues #224 to
#318, the GitHub run of `main` at `11ac06b` and the official runs of the BIST and US versions.

| Area | State |
|------|-------|
| Phase 2D risk engine | Final-closed (#114 / PR #115) |
| Phase 2E decision engine | Final-closed (#128 / PR #129) |
| Gate A market data | Cleared for XIST daily through Yahoo Finance (#132 / PR #143, 2026-09-28) |
| Financial Phase 1: crypto 1H strategy | Merged (PR #150, 2026-12-25); the replay's outcome is CHANGE (M1-8, [evidence](docs/CRYPTO_1H_REPLAY_EVIDENCE.md)); rounds 1 and 2 of the versions NOT KEEP, so DEC-1 retires the strategy (M2-2, M2-3, [rounds](docs/CRYPTO_STRATEGY_ROUNDS.md)); since M2-4 (#202) the app opens no new crypto positions |
| Development plan | [Section 3 of the plan](DEVELOPMENT_PLAN.md#3-issue-list) holds the state of every issue |
| Phase 3A AI foundation | Complete (#133, closed 2026-12-27): schemas and mock (#144), shadow service (#147), audit store (#199) and the loop of the command line with the mock (`--ai-mode shadow`, #206). No vendor adapter |
| BIST strategy | Ended on 2026-12-27: round 1 of B1 to B4 (DEC-8) and the last round of B1 and B2 with the idle money in dollars (DEC-16) both gave RETIRE on 2010 to 2022 ([evidence](docs/BIST_STRATEGY_TEST.md)). The exam (2023 to November 2026) was never opened |
| US stocks (M10) | Ended on 2026-12-30: of U1 to U4 (DEC-11) only U4 passed round 1 on 2017 to 2021, and it failed the last exam on 2022 to November 2026 ([evidence](docs/US_STRATEGY_TEST.md)). The free prices are on the maintainer's computer ([what they hold](docs/US_STOCK_DATA_SOURCES.md#what-the-free-data-really-hold)) |
| Automatic trading | On hold since 2027-01-01 (DEC-17), to be taken up again later: [checkpoint](docs/AUTO_TRADING_CHECKPOINT.md) |
| Panel for daily use (M11) | Built: position size (#267, #294, #305, #312, #315), state of Bitcoin, SPY and the BIST 100 with a list of its own (#270, #273, #278, #291, #295), portfolio beside the indices (#272, #278, #282, #303, #306, #311, #318), pictures (#289, #290), prices from Alpaca (#266) and the central bank (#277), daily message (#284, #288, #307). A task of Windows sends the message every morning at 09:00, the first time on 2027-01-02. Open: a week of use by the maintainer, and their key of the central bank |
| News (Gate C) | Normalized record, provider contract and offline fake (#223); sources studied (#224, [study](docs/NEWS_SOURCES.md)), none chosen (DEC-9) |
| ML research R0 | Plan written (#148, [plan](docs/ML_RESEARCH_PLAN.md)); R1 rests with automatic trading and waits for the maintainer's yes |
| Codex workflow and automation queue | Not in use since 2026-12-20 |

**Next step:** the maintainer uses the panel for a week, which is the gate of M11, and gets the free
key of the central bank. No strategy of crypto, BIST or US stocks has passed its test, so M3, the
paper run, has nothing to run.
[DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md) holds the order of work, the maintainer's decisions
and the issue list; the implementation chat takes one issue at a time.

**Purpose:** Concise operational status checkpoint. Dynamic status facts (test baseline, protected-data hash, provider scope, automation state) live here so that the long-lived architecture contract (`ARCHITECTURE.md`) and the Phase 2A0 design contract (`PHASE_2A0_DESIGN.md`) remain stable. Where this file and stale prose in long-lived documents conflict, this checkpoint and the code/git history win.

## Current baseline

- Full suite on `main` at `11ac06b`
  ([GitHub run 53268160445](https://github.com/erenkaracafd/trading-tool/actions/runs/53268160445)):
  **4,414 passed**.
- Since #154 GitHub runs the full suite on every pull request to `main` and every push to
  `main` (`.github/workflows/tests.yml`: `windows-latest`, Python 3.13, the three
  requirements files, read-only token, no secrets). The results are on GitHub; which runs
  count as evidence is in the testing policy of [AGENTS.md](AGENTS.md#testing-policy).
- Execution mode: **paper trading only**. No real-money execution path exists.
- Protected `trades.json`: the tracked file is unchanged. The SHA-256 of a Windows (CRLF)
  checkout is `4244808462B50B38DAD6B9D66DDE60A71E3BEFF0D7243FBD4649CFB29017A271`.
  Running the app writes the maintainer's paper ledger into the working copy, so a local
  difference is normal. Never commit, reset or overwrite it.

## M11: the panel for daily use (#266 to #318)

A page of its own beside the dashboard of the crypto strategy. It shows and calculates, never says
buy or sell, and imports no execution code.

- `panel.cmd` starts `panel.py` on this computer only (`127.0.0.1`). The texts are in Turkish, made for
  one reader who knows neither finance nor software.
- Position size (`trade_tool/panel/position_size.py`): the quantity whose loss at the stop stays within
  0.5% to 1% of the capital, in `Decimal`, rounded down, never more than the capital buys.
  `turkish_numbers.py` reads `100.000` and `47,50` and refuses what is not clear.
- State of the market (`market_state.py`, `prices.py`, `market_section.py`): for Bitcoin, SPY, the
  BIST 100 and every entry of the list the side of the 200-day average, ATR14 against the thirds of
  its own last year, and the fall from the peak of 52 weeks. The BIST 100 has closes only, so there
  the daily change stands in for the ATR. Closed days only, and no price older than 14 days. The page
  asks a source at most once in 15 minutes, the central bank once in 6 hours, also after a failure,
  and the calculator never waits for a price.
- The list (`storage/panel/watchlist.json`) is the panel's own. An entry fills the calculator with its
  last close and a stop 2 x ATR14 below it. Yahoo is asked for stocks of Borsa Istanbul only after the
  maintainer has switched it on (`settings.py`); the switch says that Yahoo's terms do not allow
  collecting prices by program.
- Portfolio (`positions.py`, `portfolio.py`, `portfolio_section.py`): purchases entered by hand in
  `storage/panel/positions.json`, with the version before as a copy, and what they have brought in
  lira and in dollars, with the largest fall, beside the same dollars in SPY and in the BIST 100, both
  with dividends. What cannot be told says `Belli değil`, with the reason. The open risk goes into the
  calculator. The box of a purchase shows its stop and says when the last close is at it or below.
- Stocks with a short history get what it can tell. For that the Yahoo adapter has an opt-in,
  `short_history`; every other caller still gets the refusal. ATR14 counts from the 14th day.
- Daily message (`message.py`, `telegram.py`, #284): `python -m trade_tool.panel.message` prints it,
  `--connect` stores the chat that wrote to the bot in `storage/panel/message.json`, `--send` sends it
  there. It holds words and percentages, no amounts and no prices, and never asks Yahoo. The token
  `TELEGRAM_BOT_TOKEN` is part of Telegram's address, so no error, log or output shows it. On the
  maintainer's computer a task of Windows, set up on 2027-01-02, runs it with `pythonw` every day at
  09:00, or later when the computer was off. Windows does not start a task again after exit code 1 (tried), so
  `--send` tries three more times, 10 minutes apart, when Telegram cannot be reached (#288), or when
  Bitcoin, SPY or the BIST 100 has no price for a reason that may pass (#307). The first message by
  the task went out on 2027-01-02 at 09:00.
- The last day (#291): `MarketState` also has the change of the last close and whether it crossed the
  200-day average. Boxes and message put both into words; the message names the day of a close that is
  older than yesterday, so that Friday's news is not told three times as new.
- Pictures (`charts.py`, #289, #290): closes of a year with the 200-day average, closes since a purchase
  with its price and its stop, and the open purchases by day in dollars beside the same dollars in SPY
  and in the BIST 100 (`open_by_day` in `portfolio.py`, whose last row is the box). Each is behind the
  switch `Grafiği göster`; only the picture of a market asks for prices, and only while it is on. Every
  word and number in them is written by the panel, in Turkish.
- An entry of the list is one line that opens (#295). `Bunu aldım, karneme yaz` fills the form of a
  purchase with the numbers of the calculator and saves nothing (#294): the page is drawn once more at
  its end, because a callback would get the numbers from before the last typing. An empty panel says in
  three sentences what to do first (#298).
- Lira and dollars (#305, #315): an amount in `Toplam paran` belongs to the currency it was typed in,
  whether the currency changes by a choice from the list or by a click. Until then `100.000` typed as
  lira counted as 100,000 dollars once an entry in dollars was chosen. The forms
  of `Karnem` ask in the money of the market, and no price goes into them in another one. Nothing is
  converted. The amount last typed in each currency is kept in `storage/panel/calculator.json` for the
  next visit (#312).
- Changing what was entered (#303): a part of a purchase can be sold, and becomes a purchase of its own;
  quantity, price, day and stop can be changed; a sale can be taken back. Each box says what was paid
  and what it is worth, or what the sale brought (#318).
- Without a price (#306): `Hepsi birlikte` shows the figures of the purchases that have one and names the
  others. The open risk for the calculator still says nothing then, because one that is too small would
  be worse than none.
- A price and its day (#311): beside the warning for a price more than 25% away from the close, a small
  line says when it lies more than 1% outside what was traded on its day (for a coin also on the day
  before), or when the stock was not traded then. Of the 444 pure bonus issues in the exchange's lists
  of 2010 to 2022 (without December 2011), 42% gave between 2% and 25%: the warning alone misses them.
- The figures of `Karnem` and of the list were compared with raw prices of Binance and Alpaca on
  2027-01-02, for five trial purchases and a sale: all 27 were equal. The lira side waits for the key
  of the central bank.
- Checked against the raw prices of Binance and Alpaca on 2027-01-02, by hand and again after the first
  message of the task: every word and percentage about Bitcoin and SPY was right.
- The central bank's data system EVDS (`market_data/evds.py`, `panel/turkey.py`, #277) gives the BIST
  100, its return index and the dollar rate with the free key `EVDS_API_KEY`. Not yet tried against the
  real service, because the key is not there yet.
- The data layer has an Alpaca adapter for daily candles of US stocks and the funds of NYSE Arca
  (#266). It gives closed days only, is used only by a caller that passes `alpaca_keys`, and cannot
  stand beside a Twelve Data key. It was tried against the real service by the planning chat.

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

## M5-1: BIST analysis without a key, dashboard (#207)

- The dashboard section "Multi-market & unified daily analysis" has a choice "Stock prices
  from": Twelve Data (the default) or Yahoo Finance (Borsa Istanbul only, no key). It lives in
  the session and nothing switches on its own.
- With Yahoo a form for one typed code (`THYAO` becomes `EQUITY:XIST:THYAO`) replaces the
  search. The daily analysis covers the XIST stocks of the watchlist and names the others. No key
  is passed on. Results name their source; those of the other source are dropped at a change.
- Stocks stay analysis-only: no position, no ledger.
- Fixed on the way: without a key, a failing crypto pair raised a `TypeError`; and a stock added
  to the watchlist stayed unselected in the scan list of a browser.
- Live check on 2026-12-27 without a key: THYAO 337.25, ASELS 364.25 and KCHOL 179.8, the closes
  of the command-line check of #195 (exchange closed for the weekend).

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
- The check of the BIST data (M5-2) reads the calendar. Nothing else does.

## M5-2: BIST candles on disk and their check (#208)

- `python -m trade_tool.market_data.stock_history --symbols ...` stores each stock's whole history
  from Yahoo Finance under `storage/history/xist/` and gives every weekday from 2013 a kind. Only
  `normal` and `no volume` days are used; nothing is repaired or adjusted. A stock can be used from
  its last jump, a change that the daily price limits cannot explain.
- Official check of 2026-12-27, the 100 stocks of BIST 100: 66 usable from 2013-01-01, 26 from a
  later first row, 8 from their last jump ([check](docs/BIST_DATA_CHECK.md)).
- Limits of the check: one source; capital increases within the price limit are invisible; no
  dividends in the prices; three level changes may be read as doubtful days.
- Nothing in the app reads the stored candles. The BIST strategy is judged on the official files of
  the exchange instead (DEC-15).

## M5-4 to M5-6: engine and rules of the BIST strategy (#226, #227)

- `trade_tool/stocks/` holds the daily stock strategy of DEC-8. `engine.py` turns the decisions of
  a close into the trades of a separate TRY account: purchases at the next opening, stops, gaps,
  the lower price limit, dividends, capital increases, costs, whole shares. `rules.py` holds B1 to
  B6 as data, and `signals.py` says for each close which stocks they buy and sell, from nothing
  later than that close.
- Both were compared with separate programs of the planning chat on made-up markets, without a
  difference.
- Nothing in the app uses the package. The rules ran on real prices once, in the official round 1 (M5-7).

## M5-7 and M5-9: official data, judgement and round 1 (#231, #235, #239, #242)

- `trade_tool/stocks/report.py` turns a run into the figures of DEC-8 (in TRY and in dollars, against
  the BIST 100 return index), compares them with the limits and says what follows.
- `python -m trade_tool.stocks` runs round 1, round 2 and the last exam on a folder of prepared data
  (`trade_tool/stocks/data.py`). Each step runs once. Round 2 and the exam first repeat the best run
  of the first period and stop when a figure or the data differ.
- `python -m trade_tool.market_data.bist_files` reads the monthly price files of the exchange, joins
  renamed codes and writes a check: 227 months, 749 stocks, 2,035,872 rows, no impossible price
  ([data](docs/BIST_OFFICIAL_DATA.md)). The files and the result stay outside the repository.
- All three were compared with separate programs of the planning chat; the differences found in the
  reader (opening price, renames after 2015) were corrected.
- `python -m trade_tool.stocks.prepare` makes the data of the test from these histories, the exchange's lists of
  capital increases and valuation ratios and the central bank's table: 282 stocks over 4,747 trading days, 1,900
  dividend days (2 without an amount), 79 days still beyond the price limit. The older files pass their check, so
  the first period starts in 2010.
- Official round 1, 2010 to 2022: RETIRE. B1 has a profit factor of 2.14 and +0.353 R in lira, but loses 54% in
  dollars, because most of its account lay idle in lira ([evidence](docs/BIST_STRATEGY_TEST.md)).

## M5-10: dollar account and last round (#245)

- `engine.run` keeps its account in US dollars when it gets the dollar rates: prices, stops and every rule stay in
  TRY; cash, equity, risk, costs, dividends and results are dollars at one rate a day, and each change of
  money has a cost. Without the rates every result is what it was.
- `report.py` judges a dollar run by the limits of DEC-16, and `python -m trade_tool.stocks --last-round` runs B1 and
  B2 on 2010 to 2022.
- Official last round: RETIRE. B1 gained 62% in dollars against 15% of the BIST 100, but with a profit factor of 1.163
  and a drawdown of 38% ([evidence](docs/BIST_STRATEGY_TEST.md)).

## M10-2: US rules in the stock engine (#253)

- `engine.Terms` holds what differs between markets: costs, dividend tax, the number of positions and
  whether stocks lock at a price limit. `US_TERMS` are the numbers of DEC-11. A run can do without a
  trailing stop and takes the price at which a stock ends (`final_prices`).
- `rules.US_VERSIONS` are U1 to U4 as data, `us_round_2` makes U5 and U6. `RuleStrategy` follows them.
- The caller passes `max_positions` of a version to `Terms`. Without it U6 would run with 10 positions.
- Tested on made-up data only. The official BIST rounds, repeated with this code, gave the same trades,
  days and figures.

## M10-3: free US prices on disk (#256, #257)

- `market_data/us_events.csv` lists what the price source lacks or gives wrongly about members of the S&P 500: 83 spin-offs,
  changes of ticker, wrong and missing splits, missing payments and three failed banks, each with an official page.
- `python -m trade_tool.market_data.us_history` stored the list of members, the daily bars of every stay in the index
  (1.9 million rows), the corporate actions and the minutes of the days with a suspicious low or high under
  `storage/history/us/` (gitignored). It runs once, an interrupted run goes on.
- The planning chat had fetched the same data with a program of its own: every bar and every action was the same.
- No price of the source goes into the repository, an issue or a chat.

- `python -m trade_tool.stocks.us_prepare` (#259) builds the data folder of the US test, `storage/history/us_test/`, from the
  stored prices without network: one history per company, spin-offs, repaired single prices, SPY with its dividends, and
  `ends.csv` with what a position closes at when a stock ends. A program of the planning chat gave the same 1.7 million rows.

## M10-4: judgement, command and official runs of the US versions (#260)

- `us_report.py` judges a run by DEC-11 against SPY with its dividends, by the yearly gain per drawdown.
  `python -m trade_tool.stocks.us` runs round 1, round 2 and the last exam; each step runs once.
- Official runs of 2026-12-30: round 1 EXAM for U4, the last exam RETIRE ([evidence](docs/US_STRATEGY_TEST.md)). By DEC-11 the US
  attempts have ended for good.

## M6-1: news record and provider contract (#223)

- `trade_tool/news/`: a checked news record with a computed content hash and a strict JSON form,
  deduplication, the answer to one request (items, instruments that are not covered, whether the
  window is complete), the `NewsProvider` protocol with its typed errors, and an offline fake.
- No real source, key or network call, and nothing else imports the package yet. The keyword score
  in `sentiment.py` is unchanged.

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
| `YAHOO_FINANCE` (YahooFinanceProvider) | EQUITY only | XIST | `1d` only | `SPLIT_ADJUSTED` only | Unsupported; service equity search returns empty | Explicit opt-in (`--equity-provider yahoo` on the command line, #195; "Stock prices from" on the dashboard, #207), keyless, max 5000 candles, no fallback; representative live smoke passed and bounded Gate A disposition accepted |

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
  (`trade_tool/market_data/calendar.py`, #203), which only the check of the stored BIST candles
  reads; XNAS and XNYS have none,
  and there is no general non-24/7 session-aware freshness/gap derivation. `sessions.py` provides
  conservative weekday templates, and the Gate A static daily diagnostic does not constitute an
  authoritative exchange calendar.
- The Streamlit equity section (2A8C plus direct lookup 2A9A and bounded scan
  universe 2A9B) is analysis-only
  and daily-only: EQUITY
  asset class only; venues XIST/XNAS/XNYS only (as returned/supported by
  the chosen source); `1d` end-of-day candles only. Twelve Data, the default, needs the
  `TWELVE_DATA_API_KEY` environment variable; Yahoo Finance (#207) needs no key, serves XIST only
  and has no search. No order execution, trade creation,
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
- Original Phase 2A deferrals remain: no intraday equities and no ETF/INDEX application support; an
  XIST calendar exists as data (#203) but the diagnostics do not use it, and XNAS and XNYS have none.
  The static weekday/session diagnostic used by Gate A is conservative daily diagnostics, not an
  authoritative exchange calendar.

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

Records of finished work from before the development plan are in
[docs/PROJECT_STATUS_HISTORY.md](docs/PROJECT_STATUS_HISTORY.md).
