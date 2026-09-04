# Gate A BIST Live Validation Result — 2026-09-04

**Issue:** #132
**Merged preparation baseline:** `2d93dfa112158a6394152730f793532c3a4dc7c7`
**Command:** `python -m trade_tool.market_data.smoke_test_twelve_data`
**Representative symbols:** THYAO, ASELS, TUPRS

## Sanitized result

| Symbol | Search | Fetch | Adjustment | Daily Data | Freshness | Result | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| THYAO | VERIFIED | SUCCESS | SPLIT_ADJUSTED | VALID | CURRENT | PASS | `EQUITY:XIST:THYAO`; 30 candles from 2026-07-27 through 2026-09-04; latest close 296.0; latest volume 44799808.0 |
| ASELS | VERIFIED | FAILURE | SPLIT_ADJUSTED | INVALID | N/A | FAIL | `EQUITY:XIST:ASELS`; `InstrumentNotFoundError` during daily fetch |
| TUPRS | VERIFIED | FAILURE | SPLIT_ADJUSTED | INVALID | N/A | FAIL | `EQUITY:XIST:TUPRS`; `InstrumentNotFoundError` during daily fetch |

## Conclusion

- The credential and provider path was validated live.
- At least one real BIST instrument works end to end with valid split-adjusted daily OHLCV data.
- Coverage for the requested representative BIST set is incomplete, so Gate A cannot be declared a full PASS.
- No silent provider substitution is authorized.
- An explicit provider-selection/coverage decision is required under issue #130 before Phase 3A is treated as unblocked.

This sanitized record contains no API key, authorization header, secret fragment, or raw request header. The validation was analysis-only and did not execute trades or modify `trades.json`.
