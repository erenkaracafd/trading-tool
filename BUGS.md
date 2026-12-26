# Characterized Behaviors and Issues

Each entry is confirmed by at least one characterization test or direct code
inspection. No entry represents an assumption.

## Verification checkpoint (documentation only)

- **Last verified:** 2026-08-16, `main` at `54c534a0a847d466c94450e69d78d73299460b37`
  (1544 tests passing). Later changes are recorded as dated dispositions below.
- **Mode:** documentation-only re-verification (Issue #40). No bug or behavior was
  fixed or changed.
- Every entry below was re-checked against the current code and its referenced test(s);
  all remain valid at this checkpoint. No entry was found fixed or superseded, so none
  was removed and no disposition was recorded.
- D4 check against the 2A8C slice: the new Multi-market daily analysis section
  (`trade_tool/streamlit_app.py`, added by PR #37) is separate code that never calls
  `gather_sentiment`, `evaluate_and_trade_all`, or `TradeExecutor`; the legacy
  crypto-panel `_scan` caching described in D4 is unchanged at this commit.
- Locations now use **stable module + class/function references** instead of fragile
  monolith-era line numbers.
- Deterministic bug fixes listed here remain **Phase 2B** work (ARCHITECTURE.md §17);
  they must not be fixed opportunistically during unrelated work.

### Disposition (2026-08-16) — issue #42, Phase 2B1

**D1 and D2 are FIXED** by the `issue-42-phase-2b1-signal-correctness` branch
(issue #42). The original row text below is kept intact and marked FIXED; the
"Expected Future Decision" cell of each row now carries the disposition and the
new evidence tests.

- **D1 (RSI zero-denominator):** `TechnicalIndicators.rsi()` now masks zero-loss
  rows to exactly 100.0 and lets zero-gain rows compute to exactly 0.0 after
  warm-up; flat (both-zero) and pre-warm-up rows stay at the neutral 50.0, and
  the output is NaN/inf-free. Evidence: `test_rsi_rising_prices_exactly_100_after_warmup`,
  `test_rsi_falling_prices_exactly_0_after_warmup`,
  `test_rsi_flat_prices_exactly_50_after_warmup`,
  `test_rsi_mixed_series_matches_independent_reference`, `test_rsi_no_nan_or_inf_any_regime`,
  and the transition/period tests in `tests/test_indicators.py`.
- **D2 (partial SMA200):** `TechnicalIndicators.sma_ready()` and the `sma_ready`
  column emitted by `apply_all()` provide boolean full-window readiness (NaN
  closes delay readiness). `SignalGenerator.generate()` fails closed on a
  missing or malformed `sma_ready` column and gates ONLY new `long_entry` /
  `short_entry` signals on readiness; exits are never gated. The numeric
  partial-window `sma()` remains for display. Evidence: `TestSMAReady` and
  `test_apply_all_adds_sma_ready` in `tests/test_indicators.py`, and
  `TestSMAReadinessGating` in `tests/test_signals.py`.

### Disposition (2026-08-16) — issue #43, Phase 2B2

**B1 and D10 are FIXED** by the `issue-43-phase-2b2-persistence-correctness`
branch (issue #43). The original row text below is kept intact and marked
FIXED; the "Expected Future Decision" cell of each row now carries the
disposition and the new evidence tests.

- **B1 (wrong top-level JSON type):** `TradeExecutor._load()` now requires the
  parsed persisted state to be a JSON object before any `.get()`; a list,
  string, number, boolean, or null top level raises a classified `ValueError`
  that enters the existing backup-and-fresh-start path (best-effort backup of
  the original file, warning without state-content leakage, fresh paper
  portfolio, no unhandled exception). `ValueError` and `AttributeError` were
  added to the caught exceptions so nested malformed shapes rejected by the
  existing constructors/operations fail through the same path. The original
  corrupt file is never overwritten during load; a later explicit save keeps
  the existing atomic-save behavior. Evidence: `test_non_object_json_backs_up_and_resets`
  (list, string, number, float, boolean, null) and
  `test_backup_failure_still_resets_fresh` in `tests/test_persistence.py`.
- **D10 (legacy position ID collision):** after all loaded records are parsed,
  `_load()` restores both ID counters collision-free. Valid existing trade IDs
  are collected from the trade log; valid existing position IDs are collected
  from active positions and the trade log. A missing counter (legacy state) is
  inferred as `max(existing) + 1` (or 1 when no IDs exist); a valid but stale
  counter is advanced deterministically to `max(existing) + 1`; a valid
  counter already above the observed maximum is preserved; existing record IDs
  are never renumbered, and OPEN/CLOSE records sharing a position ID count it
  once. Invalid counters (bool, non-integer, non-positive, null, NaN-like)
  fail closed as incompatible state rather than being silently coerced.
  Evidence: `test_legacy_position_id_restored_collision_free`,
  `test_missing_counters_infer_max_plus_one_sparse_ids`,
  `test_stale_counters_advance_to_max_plus_one`,
  `test_counter_equal_to_max_still_advances`, `test_higher_safe_counters_preserved`,
  `test_position_ids_from_active_positions_only`,
  `test_position_ids_from_trade_log_only`,
  `test_open_close_shared_position_id_no_false_collision`,
  `test_invalid_counters_fail_closed`, and
  `test_next_open_close_uses_collision_free_ids_after_load` in
  `tests/test_persistence.py`.

### Disposition (2026-08-16) — issue #44, Phase 2B3 (Streamlit scan-cache config keying)

**D4 is FIXED** by the `issue-44-streamlit-scan-cache-config-key` branch
(issue #44). The original row text below is kept intact and marked FIXED;
the "Expected Future Decision" cell of the row now carries the disposition
and the new evidence tests.

- **D4 (Streamlit scan cache ignores config):** `run_streamlit_app` in
  `trade_tool/streamlit_app.py` now builds an immutable `ScanConfigKey`
  (module-level frozen dataclass) containing exactly the seven
  signal-affecting `StrategyConfig` fields (`rsi_period`, `rsi_oversold`,
  `rsi_overbought`, `macd_fast`, `macd_slow`, `macd_signal`, `sma_period`)
  and passes it to the cached `_scan` as a normally hashed argument,
  replacing the underscore-excluded `_cfg`. The config actually evaluated by
  `run_scan` is derived from that key inside the cached call
  (`ScanConfigKey.to_config()`), so the computed signals can never diverge
  from what the cache key promises. Risk/execution-only and sentiment-only
  sidebar changes no longer invalidate the scan cache (nor do they need to),
  and the 55s TTL is unchanged. Malformed signal fields (wrong types, bools,
  non-finite floats) raise `ValueError` instead of being hashed; the key
  contains primitive values only — no API keys, services, or secrets.
  Evidence: `TestScanConfigKey` and `TestScanCacheKeying` in
  `tests/test_streamlit_app.py` — e.g.
  `test_each_signal_field_changes_key`,
  `test_risk_and_sentiment_fields_do_not_change_key`,
  `test_malformed_values_raise_value_error`,
  `test_hashed_key_in_cache_args_and_no_underscore_cfg`,
  `test_run_scan_receives_config_matching_the_hashed_key`,
  `test_identical_inputs_reuse_cached_result`,
  `test_signal_config_change_recomputes`,
  `test_risk_and_sentiment_only_changes_do_not_recompute`, and
  `test_api_key_never_enters_the_scan_cache_key`.

### Disposition (2026-08-16) — issue #48, Phase 2B3

**D3 is FIXED** by the `issue-48-retry-safe-candles` branch (issue #48).
The original row text below is kept intact and marked FIXED; the
"Expected Future Decision" cell of the row now carries the disposition
and the new evidence tests.

- **D3 (one-shot-per-candle after blocked entries):** `evaluate_and_trade_symbol`
  in `trade_tool/pipeline.py` now classifies each confirmed-candle outcome as
  TERMINAL or RETRYABLE via the pure helper `_is_retryable(status, executed)`.
  Terminal outcomes — a successful LONG/SHORT entry, a successful signal exit,
  an SL/TP exit, a neutral signal with no position, a HOLD, and any unknown or
  unlisted state — set `last_processed_ts[symbol] = confirmed_ts` and persist
  exactly once per candle. Retryable outcomes — a sentiment-vetoed entry
  (action `NONE` with a `BLOCKED (SENTIMENT)` label) or a valid entry that
  returned no trade (blocked only by insufficient shared cash or the
  concurrent-position cap) — perform no timestamp write and no `_save()`, so
  the same closed candle can be retried once the blocking condition clears; a
  successful retry creates at most one trade and later calls on that candle
  are deduplicated by the existing per-candle check. An SL/TP exit now also
  marks the current confirmed candle before returning, so the same candle
  cannot immediately re-open the symbol. The `confirmed_row`/`confirmed_ts`
  computation moved above the SL/TP check (the dedup short-circuit stays
  after it); unexpected exceptions propagate without marking the candle, and
  symbols omitted from a scan (market-data failure) never mutate their stored
  timestamp. The strategy, indicators, thresholds, entry/exit economics,
  `TradeExecutor` public contract, and live-row SL/TP pricing are unchanged.
  Evidence: the reworked `TestLastProcessedTs` tests
  `test_insufficient_cash_does_not_mark_candle_retries_same_candle`,
  `test_position_cap_does_not_mark_candle_retries_same_candle`,
  `test_sentiment_block_does_not_mark_candle_retries_same_candle`, and
  `test_last_processed_ts_after_signal_exit`, plus the new `TestRetrySafety`
  suite (`test_blocked_attempts_perform_no_save`,
  `test_neutral_marks_once_and_dedups_before_evaluation`,
  `test_hold_marks_once_and_dedups_before_evaluation`,
  `test_sl_tp_exit_marks_confirmed_candle_and_blocks_same_candle_reentry`,
  `test_symbol_absent_from_data_keeps_timestamp`,
  `test_open_position_exception_propagates_without_marking`,
  `test_evaluate_exception_propagates_without_marking`,
  `test_short_sentiment_block_retries_same_candle`, and
  `test_short_cash_block_retries_same_candle`) in `tests/test_pipeline.py`.

### Disposition (2026-08-20) — issue #49, Phase 2B4

**D7 is FIXED** by the `issue-49-report-scopes` branch (issue #49). The
original row text below is kept intact and marked FIXED; the "Expected
Future Decision" cell of the row now carries the disposition and the new
evidence tests.

- **D7 (all-history "End-of-Day" report):** `trade_tool/reporting.py` now
  exposes an immutable `ReportScope` enum with exactly `SESSION`, `UTC_DAY`,
  `DATE_RANGE`, and `FULL_HISTORY`, plus one pure entry point
  `generate_report(trade_log, data, cfg, *, scope, start=None, end=None,
  day=None)` that produces one row per paired position through an explicit
  half-open `[start, end)` timezone-aware UTC window. `UTC_DAY` is one UTC
  calendar day (00:00 inclusive → next 00:00 exclusive); `DATE_RANGE` takes
  explicit aware start/end instants; `SESSION` requires a timezone-aware
  session start and an as-of instant and never infers the start from the
  oldest persisted trade; `FULL_HISTORY` reproduces the pre-change
  all-history rows. Persisted ISO-8601 timestamps are normalized to aware
  UTC, and naive datetimes, malformed timestamps, invalid scope combinations,
  missing required boundaries, and `start >= end` fail closed with
  `ValueError` — a timezone is never guessed. A persisted close at/after the
  window end renders the position OPEN at the report boundary (no leaked
  future close, exit price, reason, PnL, or future-aware post-mortem);
  closes inside the window render normally and the actual entry timestamp is
  retained even when it precedes the window. The legacy `generate_eod_report`
  remains only as a narrow compatibility path delegating to `FULL_HISTORY`
  (the CLI `--report` output is unchanged), and
  `eod_report_to_markdown`/`eod_report_to_csv` keep their pre-change default
  output unless the new keyword-only `scope`/`start`/`end` parameters are
  passed. The Streamlit app stores a timezone-aware UTC
  `report_session_started_at` exactly once per session (reruns never reset
  it), exposes a report-scope selector (default "Today (UTC)"), renders
  date-range inputs only for that scope with a visible inverted-range error
  instead of a crash, and drives the on-screen report and the downloaded
  Markdown/CSV from the identical scoped rows with truthful
  scope/window headings. Evidence: `TestReportScopeEnum`, `TestUtcDayWindow`,
  `TestUtcDayScope`, `TestDateRangeScope`, `TestSessionScope`,
  `TestBoundaryOpenSnapshot`, `TestBoundedWindowPairing`,
  `TestFailClosedValidation`, and `TestScopedMarkdown` in
  `tests/test_eod_report.py`, and `TestReportRendering` /
  `TestReportScopeSelector` in `tests/test_streamlit_app.py`. The old
  all-history characterization tests `test_eod_includes_all_history` and
  `test_multi_day_trades_all_included` were replaced by
  `test_full_history_matches_legacy_eod_rows` and
  `test_multi_day_trades_all_included_via_full_history`.

### Disposition (2026-08-30) — issue #74, Phase 2B2 Remainder

**D9 and P1 are FIXED** by the `issue-74-phase-2b2-remainder` branch (issue #74).
The original row text below is kept intact and marked FIXED; the "Expected
Future Decision" cell of each row now carries the disposition and the new
evidence tests.

- **D9 (`last_processed_ts` retrieval idiom):** `TradeExecutor._load()` now
  simplifies the dictionary access to `state.get("last_processed_ts") or {}`
  with a clarifying comment, cleanly defaulting missing keys (`None`) and
  empty dictionaries to `{}`.
- **P1 (backup timestamp collision and stale `.tmp` cleanup):**
  `TradeExecutor._load()` now uses aware-UTC microsecond timestamps
  (`%Y%m%d_%H%M%S_%f`) with automatic incrementing sequence suffixes (`_1`, `_2`,
  etc.) for corrupt backup filenames (`_generate_corrupt_backup_path`), guaranteeing
  that multiple corrupt loads in the same second or microsecond never overwrite
  prior `.bak` files. In addition, `_load()` proactively removes any stale `.tmp`
  file left by an interrupted save before attempting to load state. Evidence:
  `test_stale_tmp_file_cleaned_on_load`,
  `test_same_second_backup_collision_avoidance`, and
  `test_stale_tmp_file_overwritten_on_save` in `tests/test_persistence.py`.

#### Disposition (2026-08-30) — issue #76, Phase 2B6 (Concurrent State Safety)

**D8 and P2 are FIXED** by the `issue-76-phase-2b6-concurrent-safety` branch (issue #76).
The original row text below is kept intact and marked FIXED; the "Expected
Future Decision" cell of each row now carries the disposition and the new
evidence tests.

- **D8 and P2 (concurrent writers race and state desynchronization):**
  `TradeExecutor` now guards mutating portfolio operations (`open_position`,
  `close_position`, `reset`) with an atomic cross-platform `FileLock`
  (`storage_path.lock`) combined with thread-safety locks. Under the lock,
  `TradeExecutor` re-synchronizes its in-memory portfolio, cash, trade log, and
  ID counters with the current on-disk state before evaluating trade limits,
  executing transactions, and persisting atomic updates. Multiple concurrent
  executors (e.g. CLI unattended loop and Streamlit web app) serialize safely,
  preserve all open/closed positions in `trade_log`, correctly synchronize cash
  proceeds/deductions without overdrafting, and respect concurrent position caps.
  Evidence: `TestConcurrentSafety` (`test_concurrent_open_positions_both_preserved`,
  `test_concurrent_position_cap_respected`, `test_concurrent_cash_limit_respected`,
  `test_concurrent_close_position_syncs_proceeds`) in `tests/test_persistence.py`.

### Disposition (2026-12-25) — PR #150, Financial Phase 1 crypto strategy

PR #150 (merged at `cfa511a`) changed three intentional simplifications for the crypto path.
Their rows below are updated:

- **S1:** risk-engine entries record a 2x ATR14 stop that a 2.5x ATR14 trailing stop
  tightens, and no take-profit by default.
- **S2:** the RSI thresholds matter only for the analysis-only daily and equity scans.
- **S5:** risk-engine crypto entries use 1.5x isolated margin; other positions stay at 1x.

The sentiment veto behind D5 is off by default; the score is still recorded. No other entry
was re-verified for this disposition.

### Disposition (2026-12-26) — issue #157, M1-3 entry window

D3 stays fixed, with a limit in time since this change. When the strategy settings are given
(`trailing_stop`, as the app passes them), a blocked entry can be tried again on the same candle
only up to `max_entry_delay_minutes` (10) after that candle closed; later
`evaluate_and_trade_all` refuses it with `BLOCK_STALE_SIGNAL` and marks the candle. Without the
settings there is no time limit. An entry is booked at the live price of the cycle that opens
it, not at the candle's closing price. `evaluate_and_trade_symbol`, which the app does not call,
is unchanged. Evidence: `tests/test_entry_window.py`.

### Disposition (2026-12-27) — issue #185, M3-4 ledger safety

Four ways of losing a record of the paper ledger are closed:

- `reset()` overwrote the ledger. It now copies it to `<name>.<UTC time>.archive.json` first,
  and resets nothing when the copy or the new ledger cannot be written; the CLI then ends with
  exit code 2 and the dashboard shows an error.
- A save that another program blocked (Windows) was given up at once. The replace is now tried
  again for about one second before the warning.
- The pipeline saved the last processed candle without the ledger lock and without reading the
  file again, so with two processes on one ledger it could overwrite a trade of the other. This
  was left out of D8 (#76). It now goes through `TradeExecutor.mark_processed`, as every other
  change does.
- A ledger that could not be read, because another program held it, was taken for a corrupt one:
  `_load()` started a fresh portfolio, which the next save could write over the ledger, the more
  easily with the repeated replace above. Such a file is now left alone: nothing is written over
  it before it has been read. A corrupt file is handled as before.

A limit stays. A change whose save was given up is only in the memory of that process until its
next save. It is lost if the process ends before that, or if another process writes the ledger in
between (the file is then read again; nothing is merged). Evidence:
`tests/test_ledger_safety.py`.

## Verified Bugs

| ID | Classification | Location | Current Behavior | Evidence/Test | Expected Future Decision |
|----|---------------|----------|------------------|---------------|--------------------------|
| B1 | `VERIFIED_BUG` | `trade_tool/execution.py` → `TradeExecutor._load()` | `_load()` catches `(json.JSONDecodeError, TypeError, KeyError, OSError)` but a JSON list `[1,2,3]` parses successfully, then `state.get("portfolio")` raises `AttributeError` on the list object — NOT caught, crashes the app. | `test_wrong_type_json_crashes_unhandled` in `test_persistence.py` | Add `AttributeError` to the except tuple so list-typed JSON triggers backup-and-reset. **FIXED by issue #43 (Phase 2B2)** — see the dated disposition under the verification checkpoint; `_load()` now validates the top-level state is a JSON object and classifies every non-object top level (list, string, number, boolean, null) as corrupt/incompatible through the backup-and-reset path; the old characterization test was replaced by `test_non_object_json_backs_up_and_resets` and `test_backup_failure_still_resets_fresh`. |

## Design Limitations

| ID | Classification | Location | Current Behavior | Evidence/Test | Expected Future Decision |
|----|---------------|----------|------------------|---------------|--------------------------|
| D1 | `DESIGN_LIMITATION` | `trade_tool/indicators.py` → `TechnicalIndicators.rsi()` | RSI uses `avg_loss.replace(0, np.nan)` before division. A pure-trending market with ZERO losses or ZERO gains produces NaN RS → fillna(50). Monotonically rising prices always show RSI=50 after warmup, making extreme trends invisible to the indicator. | `test_rsi_zero_loss_always_produces_50` in `test_indicators.py` | Consider an alternative RS computation that handles zero-loss/zero-gain without collapsing to NaN (e.g., cap the ratio or use a small epsilon). **FIXED by issue #42 (Phase 2B1)** — see the dated disposition under the verification checkpoint; the old characterization test was replaced by `test_rsi_rising_prices_exactly_100_after_warmup`. |
| D2 | `DESIGN_LIMITATION` | `trade_tool/indicators.py` → `TechnicalIndicators.sma()` | `min_periods=1` means SMA200 returns values from the first candle onward. A symbol with 50 candles gets a 50-period average labeled "SMA200." Comparisons like `close > sma200` are valid only after SMA has converged (~200 candles). | `test_sma200_partial_window_is_average_of_available`, `test_sma200_never_returns_nan` in `test_indicators.py` | Warn or gate signals when the SMA window is not yet full, or require a minimum number of candles for signal evaluation. **FIXED by issue #42 (Phase 2B1)** — new entries are gated on `sma_ready` (see the dated disposition under the verification checkpoint); partial numeric SMA values remain for display. |
| D3 | `DESIGN_LIMITATION` | `trade_tool/pipeline.py` → `evaluate_and_trade_symbol()` | `last_processed_ts` is set unconditionally after every evaluation. A candle where entry failed due to insufficient cash, position cap, or sentiment block is never retried — the signal opportunity is lost for that candle. | `test_last_processed_ts_after_insufficient_cash`, `test_last_processed_ts_after_position_limit`, `test_last_processed_ts_after_sentiment_block` in `test_pipeline.py` | Consider distinguishing "candle processed with action" from "candle evaluated but no action possible" for metrics, or allow retry when the blocking condition clears. **FIXED by issue #48 (Phase 2B3)** — see the dated disposition under the verification checkpoint; `evaluate_and_trade_symbol` now classifies each outcome as TERMINAL or RETRYABLE via the pure helper `_is_retryable`: successful entries, signal exits, SL/TP exits, neutral, and hold are terminal (mark + persist `last_processed_ts`); sentiment vetoes and entries blocked only by cash or the position cap are retryable (no timestamp write, no save) and can succeed on the same closed candle once the blocking condition clears, after which the existing dedup prevents duplicates. The three old characterization tests were replaced by the retry-and-dedup tests in `TestLastProcessedTs` plus the `TestRetrySafety` suite in `tests/test_pipeline.py`. |
| D4 | `DESIGN_LIMITATION` | `trade_tool/streamlit_app.py` → `_scan()` (`st.cache_data(ttl=55, ...)`) | The `_cfg` parameter (leading underscore) is excluded from `st.cache_data` hashing, so changes to the mutable `StrategyConfig` object (e.g. stop-loss %, allocation, sentiment threshold in the sidebar) do not invalidate the scan cache until the 55s TTL expires. | Inspected code: `_scan` definition in `trade_tool/streamlit_app.py` | Reconsider the caching key design — either include the config hash or shorten the TTL when config changes are detected. **FIXED by issue #44 (Phase 2B3, Streamlit scan-cache config keying)** — see the dated disposition under the verification checkpoint; the cached `_scan` now receives an immutable `ScanConfigKey` (the seven signal-affecting config fields only) as a normally hashed argument and derives the scan config from it inside the cached call, so signal-affecting changes invalidate the cache immediately while risk/sentiment-only changes never refetch. Evidence: `TestScanConfigKey` and `TestScanCacheKeying` in `tests/test_streamlit_app.py`. |
| D5 | `DESIGN_LIMITATION` | `trade_tool/sentiment.py` → `SentimentAnalyzer._score_headline()` | Keyword-based sentiment has no negation handling. "Not bullish" scores as bullish because "bullish" keyword matches. The docstring explicitly documents this as a cheap heuristic, not NLP. | `test_negation_not_handled` in `test_sentiment.py` | Limitation remains. The planned News Analyst is Phase 3B SHADOW and is not implemented; it has no current execution authority. |
| D6 | `DESIGN_LIMITATION` | `trade_tool/reporting.py` → `_postmortem_for_position()` | The offsets `±5` RSI points for "fairly close to threshold" narrative are hardcoded. Affects only EOD report text, never trading decisions. | `test_stop_loss_report` in `test_eod_report.py` | Make the offset configurable or derive it from RSI period/volatility. |
| D7 | `DESIGN_LIMITATION` | `trade_tool/reporting.py` → `generate_eod_report()` and `_pair_trades_by_position()` | The "End-of-Day" report includes ALL persisted trade history with no date filter. Trades from any date appear. This is a session-summary, not a true daily report. | `test_eod_includes_all_history`, `test_multi_day_trades_all_included` in `test_eod_report.py` | Add a date-range filter parameter to `generate_eod_report()`. **FIXED by issue #49 (Phase 2B4)** — see the dated disposition under the verification checkpoint; explicit report scopes (`ReportScope.SESSION/UTC_DAY/DATE_RANGE/FULL_HISTORY`) with half-open aware-UTC windows are implemented in the pure `generate_report` entry point, `generate_eod_report` is now only a narrow FULL_HISTORY compatibility path for the CLI, the Streamlit app gains a scope selector (default "Today (UTC)"), and the old characterization tests were replaced by the FULL_HISTORY-scope tests `test_full_history_matches_legacy_eod_rows` and `test_multi_day_trades_all_included_via_full_history` in `tests/test_eod_report.py`. |
| D8 | `DESIGN_LIMITATION` | `trade_tool/execution.py` → `TradeExecutor._save()`, concurrent access | Two processes sharing `trades.json` have a last-writer-wins race — no file locking, no merge strategy. One process's changes are silently overwritten. | `test_concurrent_writers_last_wins` in `test_persistence.py` | Add file locking (fcntl/msvcrt) or use SQLite with WAL mode for concurrent access. **FIXED by issue #76 (Phase 2B6)** — see the dated disposition above; `TradeExecutor` operations (`open_position`, `close_position`, `reset`) synchronize under cross-platform `FileLock`, re-loading fresh state from disk and safely serializing mutations. Evidence: `TestConcurrentSafety` in `tests/test_persistence.py`. |
| D9 | `DESIGN_LIMITATION` | `trade_tool/execution.py` → `TradeExecutor._load()` | `last_processed_ts = state.get("last_processed_ts", {}) or {}` — the `or {}` handles both missing key (None) and empty dict (falsy). Functional but obscured. | Inspected code: `_load()` in `trade_tool/execution.py` | Simplify to `state.get("last_processed_ts") or {}` with a comment. **FIXED by issue #74 (Phase 2B2 remainder)** — simplified to `state.get("last_processed_ts") or {}` with clarifying comment. |
| D10 | `DESIGN_LIMITATION` | `trade_tool/models.py` → `TradeRecord.from_dict()` / `PositionRecord.from_dict()`; default `next_position_id = 1` in `trade_tool/execution.py` → `TradeExecutor._load()` | `position_id` collision is possible when legacy state reuses IDs: `next_position_id` defaults to 1, but existing positions may already use ID 1. New positions share IDs with old ones. | `test_legacy_position_id_reuse_detection` in `test_persistence.py` | Compute `next_position_id` as `max(existing_ids) + 1` rather than defaulting to 1. **FIXED by issue #43 (Phase 2B2)** — see the dated disposition under the verification checkpoint; both `next_position_id` and `next_trade_id` are now restored collision-free from active positions plus the trade log, and invalid counters fail closed; the old characterization test was replaced by `test_legacy_position_id_restored_collision_free` and the `TestCounterRestoration` suite. |

## Intentional Simulation Simplifications

| ID | Classification | Location | Current Behavior | Evidence/Test | Rationale |
|----|---------------|----------|------------------|---------------|-----------|
| S1 | `INTENTIONAL_SIMULATION_SIMPLIFICATION` | `trade_tool/config.py` → `StrategyConfig` (`stop_loss_pct`, `take_profit_pct`); `trade_tool/stops.py` | Risk-engine entries record a 2x ATR14 stop (kept between 0.5% and 8% of price) that a 2.5x ATR14 trailing stop tightens, and no take-profit unless one is configured. Fixed percentages (2%/5%) remain only for positions saved without a dynamic stop. | `test_open_position_with_risk_engine_sets_dynamic_sl_tp`, `test_check_dynamic_stop_loss_triggers_on_price`, and `test_stop_loss_exactly_at_threshold` in `test_execution.py`; `test_trailing_stop_level_and_ratchet` in `test_phase1_trend_breakout.py` | Preserve the percentage fallback for legacy records; new risk-enabled entries remain governed by deterministic ATR sizing and recorded price targets. |
| S2 | `INTENTIONAL_SIMULATION_SIMPLIFICATION` | `trade_tool/config.py` → `StrategyConfig.rsi_oversold = 35.0` | RSI oversold threshold is 35, more sensitive than the traditional 30. Produces more LONG candidates in the analysis-only daily scans; the crypto 1H strategy has not used RSI since PR #150. | Inspected config. | Tunable parameter — not a misconfiguration. The looser threshold was a deliberate choice for the original 7-symbol watchlist. |
| S3 | `INTENTIONAL_SIMULATION_SIMPLIFICATION` | `trade_tool/execution.py` → `TradeExecutor.close_position()` | PnL floored at zero — a position cannot lose more than its margin. No liquidation engine is modeled. | `test_pnl_floor_at_zero_equity` in `test_execution.py` | Documented in the `app.py` module docstring (simulation assumptions). |
| S4 | `INTENTIONAL_SIMULATION_SIMPLIFICATION` | `trade_tool/signals.py` → `get_confirmed_row()`; minimum-3-candles check in `trade_tool/market_data/providers/ccxt_crypto.py` → `DataFetcher.fetch_ohlcv()` | Minimum 3 rows required; `iloc[-2]` is the confirmed candle. For exactly 1 row (theoretical, blocked by min check), falls back to `iloc[-1]`. | `test_get_confirmed_row_selects_second_to_last`, `test_get_confirmed_row_single_row_fallback` in `test_pipeline.py` | The minimum-candle check in `DataFetcher.fetch_ohlcv()` makes single-row fallback effectively unreachable. |
| S5 | `INTENTIONAL_SIMULATION_SIMPLIFICATION` | `trade_tool/execution.py` → `TradeExecutor.open_position()` | Risk-engine crypto entries use 1.5x isolated margin (`margin = notional / 1.5`) and PnL accrues on the notional. Every other position stays at 1x: `coin_amount = margin / price` for both LONG and SHORT. A SHORT "borrows" and sells `amount` units at `price`. | `test_short_profitable_close` in `test_execution.py`; `test_leveraged_pnl_accrues_on_notional` in `test_phase1_trend_breakout.py` | Documented in the `app.py` module docstring as a simplified perpetual-futures-style simulation. |
| S6 | `INTENTIONAL_SIMULATION_SIMPLIFICATION` | `trade_tool/sentiment.py` → `SentimentAnalyzer.__init__` (`fng_ttl=1800`, `news_ttl=600`) | Sentiment is cached independently of market data. News sentiment can be up to 10 minutes old. | `test_fng_cache_reuse_before_ttl`, `test_news_cache_reuse_before_ttl` in `test_sentiment.py` | Intentional — news sentiment changes slowly; per-second freshness is unnecessary. |

## Behaviors Requiring Product Decisions

| ID | Classification | Location | Current Behavior | Evidence/Test | Decision Needed |
|----|---------------|----------|------------------|---------------|-----------------|
| P1 | `BEHAVIOR_REQUIRING_PRODUCT_DECISION` | `trade_tool/execution.py` → `TradeExecutor._save()` / `_load()` | Stale `.tmp` files from interrupted writes are overwritten on next save, but never proactively cleaned. Two crashes within the same second produce colliding `.corrupt.<timestamp>.bak` backup filenames (second-resolution timestamps). | `test_same_second_backup_collision_avoidance`, `test_stale_tmp_file_cleaned_on_load` in `test_persistence.py` | Decide: clean up `.tmp` files on load, or accept the minor disk clutter? Use microsecond precision in backup filenames? **FIXED by issue #74 (Phase 2B2 remainder)** — see the dated disposition above; `_load()` proactively removes stale `.tmp` files on startup, and `_generate_corrupt_backup_path` provides aware-UTC microsecond timestamps with collision-avoidance sequence suffixes (`_1`, `_2`, etc.). Evidence: `test_stale_tmp_file_cleaned_on_load`, `test_same_second_backup_collision_avoidance`, and `test_stale_tmp_file_overwritten_on_save` in `tests/test_persistence.py`. |
| P2 | `BEHAVIOR_REQUIRING_PRODUCT_DECISION` | `trade_tool/execution.py` → `TradeExecutor._save()`, concurrent access | No concurrency protection. CLI + Streamlit running simultaneously will race. | `test_concurrent_open_positions_both_preserved` in `test_persistence.py` | Decide: accept the risk (document it), add file locking, or prevent concurrent access by design (single-process architecture)? **FIXED by issue #76 (Phase 2B6)** — see the dated disposition above; cross-platform `FileLock` and state re-synchronization added to `TradeExecutor`. Evidence: `TestConcurrentSafety` in `tests/test_persistence.py`. |

## Runtime Dependency Note

[requirements.txt](requirements.txt) pins the runtime packages (issue #153),
[requirements-dev.txt](requirements-dev.txt) the test tooling and
[requirements-yahoo.txt](requirements-yahoo.txt) the optional `yfinance`. Only these
direct dependencies are pinned: there is no lock file, `pyproject.toml`, `setup.py` or
`Pipfile`. What the runtime packages are for:

- `numpy` — indicator calculations
- `pandas` — DataFrame operations
- `ccxt` — exchange data fetching
- `requests` — sentiment API calls and the Twelve Data adapter transport (optional
  for core trading; degrades gracefully)
- `streamlit` — web UI (optional, only for `streamlit run`)
- `plotly` — charting (optional, only for Streamlit charts)
