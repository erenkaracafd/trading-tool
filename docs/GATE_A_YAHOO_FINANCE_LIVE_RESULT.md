# Gate A Yahoo Finance representative live evidence

Issue #141; provider decision #136; final Gate A owner #132.
**Overall Yahoo representative smoke: PASS. Gate A NOT CLEARED.**
This evidence neither closes nor supersedes #132. Phase 3A (#133) remains blocked.

## Run and request

- Date: 2026-09-22. Actual per-symbol evaluation timestamps (UTC):
  THYAO `09:31:15.999259Z`, ASELS `09:31:16.384421Z`, TUPRS `09:31:16.764418Z`.
- Environment: project-local Windows virtual environment; `yfinance==1.7.0`.
- Command (exit 0):

```powershell
.venv\Scripts\python.exe -m trade_tool.market_data.smoke_test_yahoo_finance --limit 300
```

Each request used its direct canonical `EQUITY:XIST:<symbol>` identity, mapped to
`<symbol>.IS` with native venue `IST`; no search or provider fallback occurred.
All requests used `1d`, `SPLIT_ADJUSTED`, limit `300`, and bounded period `600d`.
History arguments were `start=None`, `end=None`, `prepost=False`, `actions=False`,
`auto_adjust=False`, `back_adjust=False`, `repair=False`, `keepna=False`,
`rounding=False`, and `timeout=10.0`. The adapter uses `Close`, never `Adj Close`.

## Observed per-symbol results

| Canonical identity | Native symbol | Rows | First UTC daily label | Latest UTC daily label | Latest close | Latest volume | Validation | Freshness | Result |
|---|---|---:|---|---|---:|---:|---|---|---|
| EQUITY:XIST:THYAO | THYAO.IS | 300 | 2025-07-21 00:00:00Z | 2026-09-22 00:00:00Z | 296.5 | 14857233 | VALID | CURRENT | PASS |
| EQUITY:XIST:ASELS | ASELS.IS | 300 | 2025-07-21 00:00:00Z | 2026-09-22 00:00:00Z | 378.25 | 7092344 | VALID | CURRENT | PASS |
| EQUITY:XIST:TUPRS | TUPRS.IS | 300 | 2025-07-21 00:00:00Z | 2026-09-22 00:00:00Z | 412.0 | 8856619 | VALID | CURRENT | PASS |

Every fetch succeeded; all error categories/details were null. Output ended with
`OVERALL: PASS` and `Gate A NOT CLEARED; #132 owns final representative-universe disposition.`

## Validation and session diagnostics

Strict normalized-data validation passed for all three: numeric finite OHLCV,
positive prices, non-negative volume, valid OHLC relationships, ascending unique
UTC timestamps, and exactly 300 candles. Exchange-local dates were reconstructed
as UTC-midnight daily labels rather than shifted by timezone conversion.

All three diagnostics reported `Europe/Istanbul`, an open regular session
`10:00-18:10`, current local date `2026-09-22`, and expected completed session date
`2026-09-21`. Freshness was CURRENT because the latest label matched the current
venue trading day. The latest daily candle was observed during the session and
may still be forming; CURRENT is not a claim of final end-of-day prices or volume.

The reused diagnostic is based on static weekday templates, not an authoritative
exchange calendar. Holidays, half-days, exceptional closures, and provider EOD
publication delays are unrepresented. This is a single representative live run,
not proof of wider universe coverage, historical correctness, or future availability.

## Scope, safety, and disposition

- Yahoo remains an explicit opt-in at the composition boundary for XIST daily
  equities only. Existing CLI/Streamlit callers are unchanged.
- No Twelve Data/CCXT implementation changed, no provider substitution occurred,
  and no execution, risk, accounting, persistence, or AI authority changed.
- No API key, credential, or secret appears in this evidence.
- Worktree `trades.json` SHA-256 before and after validation was identical:
  `4244808462B50B38DAD6B9D66DDE60A71E3BEFF0D7243FBD4649CFB29017A271`.
  The original checkout's pre-existing edited file was separately preserved with
  unchanged SHA-256 `3061E8840938BBC518E7BEB6A308E266137CED6D1705E23BD5EC6DD5E8439F05`.
- The unofficial client, lack of service guarantee, and personal/research licensing
  assumptions accepted on #136 still apply. Commercial/production use requires
  reconsideration. This dependency change requires human review; PR stays draft.
- #132 must record the final representative-universe disposition. This result does
  not clear Gate A or permit Phase 3A.

Architecture disposition: no contract conflict. Historical concrete-provider lists
in `ARCHITECTURE.md` and the runtime dependency note in `BUGS.md` predate this
approved addition; those excluded files remain unchanged. Current operational
provider scope and measured validation belong in `PROJECT_STATUS.md`.
