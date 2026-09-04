# Gate A — Real BIST Market Data Live Validation Guide

**Issue:** #132  
**Roadmap Contract:** `EXTERNAL_DATA_INTEGRATION_PLAN.md` (Gate A)  
**Execution Mode:** Paper trading only (Analysis only; NO trading execution side effects)  

---

## 1. Safety & Secret Boundary

> [!CAUTION]
> **NEVER paste, commit, log, or share your actual `TWELVE_DATA_API_KEY`.**  
> Do not paste the key into GitHub issue comments, pull request descriptions, or conversation prompts with AI assistants.

- The repository is configured to read `TWELVE_DATA_API_KEY` strictly from process environment variables.
- The API key is transmitted exclusively to the official Twelve Data HTTPS endpoint via the existing provider `Authorization: apikey <key>` header.
- The key is never printed, never logged, never persisted to disk, never placed in URL query parameters, and never included in returned diagnostics or exception text.
- `.env` is gitignored; `.env.example` contains only an empty template variable.
- This validation is **analysis-only**: it never executes orders, never touches `trades.json`, never accesses `TradeExecutor`, and never writes to audit logs.

---

## 2. Step-by-Step User Procedure

### Step 1: Obtain API Key
Obtain a valid API key from [Twelve Data](https://twelvedata.com/).

### Step 2: Set Environment Variable Locally
Set the variable in your local shell session. Do **not** write it to committed files.

**Windows PowerShell:**
```powershell
$env:TWELVE_DATA_API_KEY = "YOUR_TWELVE_DATA_API_KEY"
```

**Linux / macOS (Bash / Zsh):**
```bash
export TWELVE_DATA_API_KEY="YOUR_TWELVE_DATA_API_KEY"
```

**Windows Command Prompt (cmd.exe):**
```cmd
set TWELVE_DATA_API_KEY=YOUR_TWELVE_DATA_API_KEY
```

### Step 3: Run the Safe Live Smoke Test
Execute the dedicated Gate A smoke test command from the repository root:

```bash
python -m trade_tool.market_data.smoke_test_twelve_data
```

By default, the utility evaluates three representative BIST (XIST) equities:
`THYAO`, `ASELS`, and `TUPRS`.

To evaluate specific or additional symbols:
```bash
python -m trade_tool.market_data.smoke_test_twelve_data --symbols THYAO,ASELS,TUPRS,GARAN
```

### Step 4: Verify the Safe Diagnostic Output
The utility will:
1. Search and resolve the canonical instrument on XIST via provider search (e.g. `EQUITY:XIST:THYAO`).
2. Resolve provider mapping through `MarketDataService`.
3. Fetch normalized split-adjusted daily OHLCV candles (`AdjustmentPolicy.SPLIT_ADJUSTED`, `Timeframe('1d')`).
4. Validate OHLCV price relationships, positivity, monotonicity, and finite, non-negative volume.
5. Perform conservative session and freshness diagnostics respecting Istanbul time (`Europe/Istanbul`) and market hours (10:00 - 18:10 local regular template).
6. Print the sanitized summary.

---

## 3. Results Reporting Template

After running the smoke test, copy and paste the clean output summary (which contains **zero secrets**) into the review issue/discussion.

Standard report template output by the utility:

```text
Provider configured: YES
Query: [e.g. THYAO]
Search status: [VERIFIED / NOT_FOUND / ERROR]
Search error category: [None / Error type]
Instrument: [e.g. THYAO]
Canonical ID: [e.g. EQUITY:XIST:THYAO]
Venue: XIST
Provider mapping: TWELVE_DATA (symbol=THYAO, venue_id=BIST)
Adjustment: SPLIT_ADJUSTED
Fetch mode: [SEARCH_VERIFIED / DIRECT_CANONICAL_PROBE]
Fetch status: [SUCCESS / FAILURE]
Candle count: [e.g. 30]
First candle timestamp: [e.g. 2026-08-01 00:00:00+00:00]
Latest candle timestamp: [e.g. 2026-09-02 00:00:00+00:00]
Latest close: [e.g. 312.50]
Latest volume: [e.g. 25419821.0]
Daily-data status: [VALID / INVALID]
Session status: [e.g. Europe/Istanbul (Open / Closed)]
Freshness assessment: [CURRENT / POSSIBLY_STALE / UNKNOWN]
Freshness limitation: [Derived from static regular weekday session template...]
Error category: [None / Error type]
PASS/FAIL: [PASS / PARTIAL / FAIL]
```

---

## 4. Exit Criteria for Gate A

### Live result status (2026-09-04)

Live validation has been executed, and the sanitized representative result is recorded in
[`GATE_A_BIST_LIVE_RESULT_2026-09-04.md`](GATE_A_BIST_LIVE_RESULT_2026-09-04.md).
The representative set did not achieve a full PASS: THYAO passed, while ASELS and TUPRS
failed daily fetch with `InstrumentNotFoundError` after successful VERIFIED searches.
Gate A remains unresolved pending an explicit coverage/provider decision under issue #130.

Gate A is considered **PASSED** when:
1. The user's live test with their real key succeeds for representative BIST equities (`THYAO`, `ASELS`, `TUPRS`).
2. Provider search verifies exact XIST instruments.
3. Daily split-adjusted OHLCV data is returned with valid numeric fields and monotonic UTC timestamps.
4. Session/timezone diagnostics are consistent with the static XIST regular-session template, with explicit limitations for exchange holidays, half-days, exceptional closures, and provider publication delay.
5. No secret has entered git or logs.
6. Upon confirmation, Gate A is marked complete in `PROJECT_STATUS.md`, unlocking Gate B / Phase 3A.
