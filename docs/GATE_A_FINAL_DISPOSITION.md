# Gate A final representative validation and proposed disposition

Issue [#132](https://github.com/erenkaracafd/trading-tool/issues/132), roadmap
[#130](https://github.com/erenkaracafd/trading-tool/issues/130), provider decision
[#136](https://github.com/erenkaracafd/trading-tool/issues/136).

> **Accepted on 2026-09-28:** PR #143 was merged and #132 closed, so Gate A is cleared for
> this bounded scope. The provider issue #136 was closed on 2026-12-25. The text below is the
> record as written before acceptance.

**Fresh representative smoke: PASS. Effective Gate A: NOT CLEARED.**
**Delivery state: draft / READY_FOR_HUMAN. Phase 3A (#133): NOT STARTED.**
Proposed disposition: accept the approved Yahoo XIST daily representative evidence
for Gate A after the remaining review/publication checks pass. Clearance takes
effect only after a human accepts and merges this disposition and #132 closure is
verified. Only then may #133 receive its own bounded planning; this delivery does
not implement Phase 3A. #136's owner decision is delivered, but that issue remains
open administratively; this work does not close or rewrite it.

## Historical evidence and merged prerequisite

Human-merged PR [#142](https://github.com/erenkaracafd/trading-tool/pull/142) on
2026-09-28 delivered #141 at reviewed main
`82b25e86d1ec9407359e8ab2684df246519f9f92`; #141 is closed. This final run tests that
implementation from branch `issue-132-gate-a-final-disposition` at the same SHA,
in an isolated clean worktree before these documentation edits. Only documentation
changes are authorized here. Publication validation must be bound to the final
committed SHA in the canonical draft PR record, rather than a self-referencing SHA
inside this document.

Preserved historical records:

- [2026-09-04 Twelve Data result](GATE_A_BIST_LIVE_RESULT_2026-09-04.md): THYAO
  passed; ASELS/TUPRS search VERIFIED but daily fetch failed with
  `InstrumentNotFoundError`. Overall representative result FAIL; no commercial
  or subscription cause is inferred.
- [2026-09-22 Yahoo result](GATE_A_YAHOO_FINANCE_LIVE_RESULT.md): THYAO, ASELS,
  TUPRS each returned 300 VALID CURRENT candles, smoke PASS during an open session;
  Gate A remained NOT CLEARED.

These records are unchanged. The new observation does not rewrite either run.

## Fresh run and environment

- Run started UTC: `2026-09-28T13:10:36.6419842Z`.
- Command below exited **0**, reporting `OVERALL: PASS` and
  `Gate A NOT CLEARED; #132 owns final representative-universe disposition.`
- Project-local Windows virtual environment: Python **3.13.15**, installed
  `yfinance==1.7.0`, `.venv\Scripts\python.exe` in the isolated worktree. The
  `.venv` junction references the existing project-local environment; no packages
  were installed or upgraded for this documentation delivery.

```powershell
.venv\Scripts\python.exe -m trade_tool.market_data.smoke_test_yahoo_finance --limit 300
```

Every direct canonical request used `YAHOO_FINANCE`, native venue `IST`, timeframe
`1d`, adjustment `SPLIT_ADJUSTED`, and exactly `limit=300`. There was no search,
provider substitution, or fallback. The existing bounded history request was
unchanged: `interval="1d"`, `period="600d"`, `start=None`, `end=None`,
`prepost=False`, `actions=False`, `auto_adjust=False`, `back_adjust=False`,
`repair=False`, `keepna=False`, `rounding=False`, `timeout=10.0`. Normalization
uses `Close`, not dividend-inclusive `Adj Close`.

## Observed results

All timestamps in the table are normalized UTC-midnight daily calendar labels.

| Canonical ID | Native symbol / venue | Requested / returned | First label | Latest label | Latest close | Latest volume | Validation / freshness | Result |
|---|---|---|---|---|---:|---:|---|---|
| EQUITY:XIST:THYAO | THYAO.IS / IST | 300 / 300 | 2025-07-25 00:00:00Z | 2026-09-28 00:00:00Z | 287.75 | 22580911 | VALID / CURRENT | PASS |
| EQUITY:XIST:ASELS | ASELS.IS / IST | 300 / 300 | 2025-07-25 00:00:00Z | 2026-09-28 00:00:00Z | 360.75 | 16852520 | VALID / CURRENT | PASS |
| EQUITY:XIST:TUPRS | TUPRS.IS / IST | 300 / 300 | 2025-07-25 00:00:00Z | 2026-09-28 00:00:00Z | 398.0 | 13549692 | VALID / CURRENT | PASS |

Per-symbol evaluation times UTC: THYAO `2026-09-28T13:10:48.710231Z`, ASELS
`2026-09-28T13:10:52.058625Z`, TUPRS `2026-09-28T13:10:53.196181Z`.
Each fetch status was SUCCESS; every `error_category` and `error_details` was
null. No live rate limit, provider unavailability, transport, decoding, missing-data,
or freshness failure was encountered. This is not a live test of rate-limit handling.

Strict validation passed for all three: finite numeric OHLCV, strictly positive
prices, non-negative volume, valid OHLC relationships, unique monotonically
ascending aware-UTC timestamps, and exactly 300 candles. Exchange-local dates
are reconstructed as UTC-midnight labels rather than shifted by timezone conversion.
Existing validation and freshness thresholds remain unchanged.

All diagnostics reported `Europe/Istanbul`, local date `2026-09-28`, regular
session `10:00-18:10`, session OPEN, and expected completed session date
`2026-09-25`. The latest label matched the current local trading day, so freshness
was CURRENT. The latest daily bar may still be forming: CURRENT does not certify
final end-of-day price or volume.

The diagnostic uses conservative static weekday templates. Exchange holidays,
half-days, exceptional closures, and provider end-of-day publication delays are
not authoritatively modeled. Three instruments in one representative observation
do not prove full BIST coverage, historical correctness, or future availability.

## Offline validation and protected data

Pre-edit baseline on the tested main SHA, 2026-09-28:

```powershell
.venv\Scripts\python.exe -c "import yfinance; print(yfinance.__version__)"
.venv\Scripts\python.exe -m pytest -q tests/test_yahoo_finance_provider.py tests/test_yahoo_finance_smoke.py tests/test_market_data_bootstrap.py tests/test_gate_a_market_data.py
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe -m compileall -q app.py trade_tool
```

Results: `yfinance` **1.7.0**; focused **188 passed in 7.55s**; full suite
**2,394 passed in 32.80s**; compileall exit **0**. No failures or skips were
reported. Post-documentation validation with the same commands measured focused
**188 passed in 2.75s**, full **2,394 passed in 21.06s**, and compileall exit **0**,
with no failures or skips. `git diff --check` exited **0**; exact two-path scope
and UTF-8 checks passed (no BOM, replacement characters, or doubled CRLF).
Offline evidence covers explicit classified errors/rate limits, malformed
and insufficient data, exact limits, unknown-error propagation, no fallback, and
unchanged CCXT crypto routing/default composition. These injected-fake checks are
separate from the live observation. Existing CLI/Streamlit callers still use their
existing default composition; Yahoo is explicit opt-in composition/smoke support,
with unsupported search returning no service results. This evidence does not claim
generic Yahoo UI integration.

`Get-FileHash trades.json -Algorithm SHA256` before and after baseline tests/live
run and after post-documentation validation returned the same hash, matching
protected main:

| Protected worktree file | Before SHA-256 | After SHA-256 |
|---|---|---|
| trades.json | 4244808462B50B38DAD6B9D66DDE60A71E3BEFF0D7243FBD4649CFB29017A271 | 4244808462B50B38DAD6B9D66DDE60A71E3BEFF0D7243FBD4649CFB29017A271 |

Original-checkout pre-existing edits remain outside this isolated delivery. Their
before and after hashes are identical, separately verified after post-edit checks.
`trades.json`:
`9FBB8B4765BDA8D92E1F86569AC31FE42C0202A20EF6A92081C800F51B166D16`, and
`trade_tool/streamlit_app.py`:
`1CCEFCADF0B89B3A5204FEE039FF73F859B0F05D3C2C9389349E2552AD51B95B`.
Both original-checkout files were preserved without alteration; these edited files
must never be overwritten to match the clean-worktree hash.

## Review, scope, and final acceptance

Exact change allowlist: MODIFY `PROJECT_STATUS.md`; CREATE
`docs/GATE_A_FINAL_DISPOSITION.md`. Historical documents, architecture, bugs,
roadmap, code, tests, dependencies, instructions, watchlists, decision audits, and
protected portfolio state remain outside the diff. Paper-only execution, provider
independence, deterministic risk/accounting/persistence/execution, and AI authority
boundaries are unchanged; no portfolio mutation or equity execution occurred.

Independent read-only `trading-reviewer` verdict: **APPROVE** for the actual
two-file documentation diff on 2026-09-28. The final diff including this recorded
verdict is rechecked before staging. The inspected local diff contains exactly the two allowed paths; no secrets,
credentials, debug output, generated junk, protected-data changes, or encoding
artifacts were found. Before publication, the canonical draft PR must record
committed/staged exact two-path inspection, independent **APPROVE**, and final
validation/protected-data preservation bound to the committed SHA. These remaining
checks are separate from the measured pre-edit and post-edit checks above. Any failed/missing check,
non-current live result, or protected-data mismatch leaves Gate A NOT CLEARED and
#133 blocked; it cannot be described as a successful closing delivery.

No architectural contract conflict was found. Excluded historical prose has
concrete mismatches: `ARCHITECTURE.md` provider inventories/repository structure
and first-equity-provider scorecard predate the Yahoo adapter; its immediate-next-step
section still describes the Twelve Data failure and pending #136 selection.
`BUGS.md`'s dated runtime-dependency note lists only `requirements-dev.txt` and
omits `requirements-yahoo.txt` / optional `yfinance`. Those dated records are
unchanged; current scope and dependency evidence are recorded here and in
`PROJECT_STATUS.md`.

The unofficial client, lack of SLA, and personal/research operational and licensing
assumptions accepted by the owner on #136 continue to apply. Commercial/production
use requires reconsideration; calendar limitations and provider-availability risk
remain. Proposed human acceptance covers this bounded representative Gate A
validation only. The PR must remain draft / READY_FOR_HUMAN; Codex must not mark
ready or merge it. Effective clearance requires human acceptance and merge of this
disposition plus verified #132 closure. Phase 3A remains NOT STARTED until then.
