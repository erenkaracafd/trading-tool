# Characterized Behaviors and Issues

Each entry is confirmed by at least one characterization test or direct code
inspection. No entry represents an assumption.

## Verified Bugs

| ID | Classification | Location | Current Behavior | Evidence/Test | Expected Future Decision |
|----|---------------|----------|------------------|---------------|--------------------------|
| B1 | `VERIFIED_BUG` | `_load()` line 796 | `_load()` catches `(json.JSONDecodeError, TypeError, KeyError, OSError)` but a JSON list `[1,2,3]` parses successfully, then `state.get("portfolio")` raises `AttributeError` on the list object — NOT caught, crashes the app. | `test_wrong_type_json_crashes_unhandled` in `test_persistence.py` | Add `AttributeError` to the except tuple so list-typed JSON triggers backup-and-reset. |

## Design Limitations

| ID | Classification | Location | Current Behavior | Evidence/Test | Expected Future Decision |
|----|---------------|----------|------------------|---------------|--------------------------|
| D1 | `DESIGN_LIMITATION` | `rsi()` lines 425–429 | RSI uses `avg_loss.replace(0, np.nan)` before division. A pure-trending market with ZERO losses or ZERO gains produces NaN RS → fillna(50). Monotonically rising prices always show RSI=50 after warmup, making extreme trends invisible to the indicator. | `test_rsi_zero_loss_always_produces_50` in `test_indicators.py` | Consider an alternative RS computation that handles zero-loss/zero-gain without collapsing to NaN (e.g., cap the ratio or use a small epsilon). |
| D2 | `DESIGN_LIMITATION` | `sma()` lines 443–444 | `min_periods=1` means SMA200 returns values from the first candle onward. A symbol with 50 candles gets a 50-period average labeled "SMA200." Comparisons like `close > sma200` are valid only after SMA has converged (~200 candles). | `test_sma200_partial_window_is_average_of_available`, `test_sma200_never_returns_nan` in `test_indicators.py` | Warn or gate signals when the SMA window is not yet full, or require a minimum number of candles for signal evaluation. |
| D3 | `DESIGN_LIMITATION` | `evaluate_and_trade_symbol()` lines 1293–1317 | `last_processed_ts` is set unconditionally after every evaluation. A candle where entry failed due to insufficient cash, position cap, or sentiment block is never retried — the signal opportunity is lost for that candle. | `test_last_processed_ts_after_insufficient_cash`, `test_last_processed_ts_after_position_limit`, `test_last_processed_ts_after_sentiment_block` in `test_pipeline.py` | Consider distinguishing "candle processed with action" from "candle evaluated but no action possible" for metrics, or allow retry when the blocking condition clears. |
| D4 | `DESIGN_LIMITATION` | `_scan()` lines 1462–1464 | Streamlit's `st.cache_data` excludes `_cfg` (leading underscore) from cache hashing. Changes to `rsi_period`, `macd_fast`, etc. in the sidebar do not invalidate the cache until the 55s TTL expires. | Inspected code at lines 1462–1464 | Reconsider the caching key design — either include the config hash or shorten the TTL when config changes are detected. |
| D5 | `DESIGN_LIMITATION` | `_score_headline()` lines 278–297 | Keyword-based sentiment has no negation handling. "Not bullish" scores as bullish because "bullish" keyword matches. The docstring explicitly documents this as a cheap heuristic, not NLP. | `test_negation_not_handled` in `test_sentiment.py` | Replace with AI-based news analysis (Phase 4). |
| D6 | `DESIGN_LIMITATION` | `_postmortem_for_position()` lines 1065, 1071 | The offsets `±5` RSI points for "fairly close to threshold" narrative are hardcoded. Affects only EOD report text, never trading decisions. | `test_stop_loss_report` in `test_eod_report.py` | Make the offset configurable or derive it from RSI period/volatility. |
| D7 | `DESIGN_LIMITATION` | `generate_eod_report()` lines 1150–1161, `_pair_trades_by_position()` lines 1009–1023 | The "End-of-Day" report includes ALL persisted trade history with no date filter. Trades from any date appear. This is a session-summary, not a true daily report. | `test_eod_includes_all_history`, `test_multi_day_trades_all_included` in `test_eod_report.py` | Add a date-range filter parameter to `generate_eod_report()`. |
| D8 | `DESIGN_LIMITATION` | `_save()` line 811, concurrent access | Two processes sharing `trades.json` have a last-writer-wins race — no file locking, no merge strategy. One process's changes are silently overwritten. | `test_concurrent_writers_last_wins` in `test_persistence.py` | Add file locking (fcntl/msvcrt) or use SQLite with WAL mode for concurrent access. |
| D9 | `DESIGN_LIMITATION` | `_load()` line 809 | `last_processed_ts = state.get("last_processed_ts", {}) or {}` — the `or {}` handles both missing key (None) and empty dict (falsy). Functional but obscured. | Inspected code at line 795 | Simplify to `state.get("last_processed_ts") or {}` with a comment. |
| D10 | `DESIGN_LIMITATION` | `from_dict()` in TradeRecord line 636, PositionRecord line 688 | `position_id` collision is possible when legacy state reuses IDs: `next_position_id` defaults to 1, but existing positions may already use ID 1. New positions share IDs with old ones. | `test_legacy_position_id_reuse_detection` in `test_persistence.py` | Compute `next_position_id` as `max(existing_ids) + 1` rather than defaulting to 1. |

## Intentional Simulation Simplifications

| ID | Classification | Location | Current Behavior | Evidence/Test | Rationale |
|----|---------------|----------|------------------|---------------|-----------|
| S1 | `INTENTIONAL_SIMULATION_SIMPLIFICATION` | `StrategyConfig` lines 101–102 | SL/TP are fixed percentages (2%/5%) regardless of volatility. | `test_stop_loss_exactly_at_threshold` in `test_execution.py` | Documented at lines 37–56. Volatility-based stops are a future feature (Phase 2/6). |
| S2 | `INTENTIONAL_SIMULATION_SIMPLIFICATION` | `rsi_oversold=35.0` line 95 | RSI oversold threshold is 35, more sensitive than the traditional 30. Produces more LONG candidates. | Inspected config. | Tunable parameter — not a misconfiguration. The looser threshold is a deliberate choice for a 7-symbol watchlist. |
| S3 | `INTENTIONAL_SIMULATION_SIMPLIFICATION` | `close_position()` line 935 | PnL floored at zero — a position cannot lose more than its margin. No liquidation engine is modeled. | `test_pnl_floor_at_zero_equity` in `test_execution.py` | Documented at lines 42–45. |
| S4 | `INTENTIONAL_SIMULATION_SIMPLIFICATION` | `get_confirmed_row()` lines 587–597, `fetch_ohlcv()` line 157 | Minimum 3 rows required; `iloc[-2]` is the confirmed candle. For exactly 1 row (theoretical, blocked by min check), falls back to `iloc[-1]`. | `test_get_confirmed_row_selects_second_to_last`, `test_get_confirmed_row_single_row_fallback` in `test_pipeline.py` | The minimum-candle check at line 157 makes single-row fallback effectively unreachable. |
| S5 | `INTENTIONAL_SIMULATION_SIMPLIFICATION` | `open_position()` line 879 | `coin_amount = margin / price` for both LONG and SHORT. SHORT is modeled at 1x notional — you "borrow" and sell `amount` units at `price`. | `test_short_profitable_close` in `test_execution.py` | Documented at lines 37–41 as simplified 1x perpetual-futures-style simulation. |
| S6 | `INTENTIONAL_SIMULATION_SIMPLIFICATION` | Sentiment TTLs: `fng_ttl=1800`, `news_ttl=600` lines 227–229 | Sentiment is cached independently of market data. News sentiment can be up to 10 minutes old. | `test_fng_cache_reuse_before_ttl`, `test_news_cache_reuse_before_ttl` in `test_sentiment.py` | Intentional — news sentiment changes slowly; per-second freshness is unnecessary. |

## Behaviors Requiring Product Decisions

| ID | Classification | Location | Current Behavior | Evidence/Test | Decision Needed |
|----|---------------|----------|------------------|---------------|-----------------|
| P1 | `BEHAVIOR_REQUIRING_PRODUCT_DECISION` | `_save()` line 820, `_load()` line 798 | Stale `.tmp` files from interrupted writes are overwritten on next save, but never proactively cleaned. Two crashes within the same second produce colliding backup filenames. | `test_same_second_backup_collision`, `test_stale_tmp_file_overwritten` in `test_persistence.py` | Decide: clean up `.tmp` files on load, or accept the minor disk clutter? Use microsecond precision in backup filenames? |
| P2 | `BEHAVIOR_REQUIRING_PRODUCT_DECISION` | `_save()` line 811, concurrent access | No concurrency protection. CLI + Streamlit running simultaneously will race. | `test_concurrent_writers_last_wins` in `test_persistence.py` | Decide: accept the risk (document it), add file locking, or prevent concurrent access by design (single-process architecture)? |

## Runtime Dependency Note

The repository has no `requirements.txt` or equivalent. Runtime dependencies discovered during
test setup:

- `numpy` — indicator calculations
- `pandas` — DataFrame operations
- `ccxt` — exchange data fetching
- `requests` — sentiment API calls (optional, degrades gracefully)
- `streamlit` — web UI (optional, only for `streamlit run`)
- `plotly` — charting (optional, only for Streamlit charts)
