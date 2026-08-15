# Project Status — Operational Checkpoint

**Dated:** 2026-08-15
**Base commit:** `main` at `f0c883d`
**Purpose:** Concise operational status checkpoint. Dynamic status facts (test baseline, protected-data hash, provider scope, automation state) live here so that the long-lived architecture contract (`ARCHITECTURE.md`) and the Phase 2A0 design contract (`PHASE_2A0_DESIGN.md`) remain stable. Where this file and stale prose in long-lived documents conflict, this checkpoint and the code/git history win.

## Current baseline

- Full test suite: **1496 tests passing** (project-local venv, offline/deterministic suite).
- Protected data: `trades.json` SHA-256 =
  `4244808462B50B38DAD6B9D66DDE60A71E3BEFF0D7243FBD4649CFB29017A271`.
  This file is protected by automation policy (`tools/automation/policy.json`); it must not change.
- Execution mode: **paper trading only**. No real-money execution path exists; `live=False` is used in every construction site.

## Application behavior vs foundation

### Current user-visible application behavior

- CLI (`python app.py`) and Streamlit (`streamlit run app.py`) scan the hard-coded crypto
  `WATCHLIST` (BTC, ETH, SOL, BNB, XRP, ADA, DOT vs USDT) through the Binance-oriented
  ccxt path: `DataFetcher("binance")` / `CcxtCryptoProvider`, routed via
  `MarketDataService` with `DEFAULT_ROUTE_POLICY` (only the `CCXT_BINANCE` provider is
  registered). Timeframes `15m/1h/4h/1d`, RSI/MACD/SMA200 signals, sentiment entry
  filter, shared-cash paper portfolio persisted in `trades.json`.
- Instrument search, dynamic watchlist persistence, and general equity selection are
  **not** user-visible — they are foundation capability only (see below).
- Real-money execution remains unavailable.

### Implemented foundation (not yet fully application-wired)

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
  Foundation capability only; not wired into any UI.
- Canonical-ID watchlist persistence (Phase 2A7B): `trade_tool/watchlists.py`
  (`WatchlistStore` — explicit `load`/`save`/`add`/`remove` operations; opaque
  canonical-ID strings in a versioned `{"version": 1, "canonical_ids": [...]}`
  JSON store, default file `watchlist.json`, never `trades.json`; bounded at
  100 entries; preserves user order; atomic same-directory temp-file save with
  `os.replace`; immutable tuple snapshots; fails closed on corrupt,
  invalid-UTF-8, or unsupported data and on duplicate JSON object keys;
  `save` accepts only explicit ordered `list`/`tuple` input). Persistence
  foundation only — not wired into Streamlit/CLI or scanning.
- Canonical Instrument analysis scan (Phase 2A7C): `run_instrument_scan` in
  `trade_tool/pipeline.py` — bounded (1..100), duplicate-free canonical-ID
  scan through `MarketDataService`, explicit adjustment policy per asset
  class (CRYPTO → `RAW`, EQUITY → `SPLIT_ADJUSTED`; ETF/INDEX get a
  deterministic per-instrument error without fetching), results/errors keyed
  by `canonical_id`, per-instrument `MarketDataError` isolation with
  fail-fast on programming errors; analysis-only (no execution, sentiment,
  persistence, or UI).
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
  provider facts stay at factory defaults until provider enrichment).
  Foundation only — not user-visible, not wired into
  watchlist/scan/service/UI.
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
  Foundation only: user-visible equity search/watchlist remains pending
  (not wired into Streamlit/CLI/pipeline; `DEFAULT_ROUTE_POLICY` and
  current application behavior are unchanged).
- 24/7 timing/freshness utilities: `trade_tool/market_data/timing.py`; conservative
  equity session metadata: `trade_tool/market_data/sessions.py`.
- Twelve Data daily equity adapter: `trade_tool/market_data/providers/twelve_data.py`.
- Offline characterization through Phase 2A6B:
  `tests/test_multi_market_characterization.py` (2A6A) and
  `tests/test_multi_market_discovery_characterization.py` (2A6B).
- Automation V2 bounded unattended queue: `tools/automation/`.

## Current providers and capability boundaries

| Provider | Asset classes | Venues | Timeframes | Adjustment | Search | Notes |
|----------|---------------|--------|------------|------------|--------|-------|
| `CCXT_BINANCE` (CcxtCryptoProvider) | CRYPTO only | BINANCE (SPOT) | `15m`, `1h`, `4h`, `1d` | `RAW` only | Not supported | Intraday-capable; wraps legacy `DataFetcher`; used by CLI/Streamlit today |
| `TWELVE_DATA` (TwelveDataProvider) | EQUITY only | XIST, XNAS, XNYS | `1d` only | `RAW` and `SPLIT_ADJUSTED` mapped; `TOTAL_RETURN` unsupported (explicit error) | Supported inside the adapter | Daily/EOD only; offline-first (injected HTTP session, no live validation in CI); **not** wired into application selection; no route exists in `DEFAULT_ROUTE_POLICY`, so equity instruments raise `InstrumentNotFoundError` through the default service |

The adapter existence claim ends here: no CLI/Streamlit feature can select or scan
equities at this checkpoint.

## Truthful limitations (verified at this checkpoint)

- Twelve Data adapter is daily (`1d`) only; Twelve Data's current
  zero-cost/free-validation access for XIST is treated as EOD/daily.
- Only the official XIST trial symbol (`THYAO`) was intended for free validation of the
  Twelve Data plan (Issue #8 decision record); no paid-plan assumptions belong here.
- `RAW` and `SPLIT_ADJUSTED` are mapped; `TOTAL_RETURN` is unsupported.
- No authoritative equity holiday calendar, session-aware freshness, or gap derivation
  exists: `sessions.py` provides conservative weekday templates only, and
  `MarketDataService` enriches timing metadata for known 24/7 venues only.
- Service-level search delegation now exists (`MarketDataService.search_instruments`)
  and canonical-ID watchlist persistence exists (`WatchlistStore`,
  `trade_tool/watchlists.py`) as foundation capabilities; both remain not
  user-visible, and the watchlist store is not yet wired into Streamlit/CLI or
  scanning.
- CLI and Streamlit still use the old hard-coded crypto path
  (`run_scan` with `DEFAULT_ROUTE_POLICY`); the new canonical analysis scan
  (`run_instrument_scan`, Phase 2A7C) is a foundation API that is not wired
  into the app, and canonical watchlists are still not user-visible.
- `run_instrument_scan` performs analysis only: it never executes trades,
  gathers sentiment, or writes any persistence.
- No data-result caching, rate-budget, or scanner orchestration exists.
- Live-provider behavior is not covered by the offline CI suite; all provider tests
  use injected fakes.
- No secrets belong in repository files, logs, or reports; API keys travel only via
  request headers (`Authorization`) in the Twelve Data adapter.

## Known outstanding Phase 2A work

Phase 2A is **in progress**, not complete. The roadmap sections still open:

- Roadmap 2A3 remainder — dynamic instrument selection: search, user watchlists, scan
  universes (the implemented 2A3A–D, 2A7A, 2A7B, and 2A7C slices cover
  routing/service/compatibility wiring, service-level search delegation, the
  watchlist persistence foundation, and the canonical analysis scan foundation
  only — neither the watchlist store nor `run_instrument_scan` is yet wired
  into the application).
- Roadmap 2A4 remainder — session-aware freshness for non-24/7 venues (holiday
  calendar, half-days, extended sessions).
- Roadmap 2A5 remainder — intraday equity history (the daily-only Twelve Data adapter
  is a documented deviation from the original scorecard).
- Roadmap 2A6 remainder — search/dynamic-watchlist integration into the application.

**No next implementation beyond Phase 2A8B is approved at this checkpoint.**
Phase 2A8B (deterministic application market-data composition, issue #33) is
approved and implemented at this checkpoint as foundation-only work; it is
not wired into the application (UI integration comes later). Any further
Phase 2A sub-phase requires an explicit planning decision (issue or ADR)
before implementation may begin.

## Automation V2 operating summary

The repository runs a bounded unattended issue-to-PR queue — see
[`tools/automation/README.md`](tools/automation/README.md) for full mechanics:

- Automation V2.1 is merged (PR #23): Pro-only model pin, bounded spend per run,
  optional shutdown.
- Only issues labelled `automation-ready` are selected, lowest-numbered first.
- Work is bounded: `max_issues_per_run = 3`, stops when the queue is empty or paused.
- Fail-closed by design: dirty tree, missing tools, ambiguous state, or any validation
  failure → `BLOCKED`, never a partial approval.
- Mandatory gates: built-in `trading-reviewer` `APPROVE`, full pytest suite,
  `compileall`, `trades.json` SHA-256 vs the protected hash, and an unchanged head SHA
  immediately before merge.
- Protected paths (`.github/**`, `.claude/**`, `CLAUDE.md`, `ARCHITECTURE.md`,
  `requirements*.txt`, `requirements*.in`, `pyproject.toml`, `Pipfile*`, `poetry.lock`,
  `uv.lock`, `tools/automation/**`) are never auto-merged.
- Automation changes workflow mechanics only; it never changes architectural authority
  or trading semantics.

## Protected-path PRs require human review

Any PR touching a protected path (including `ARCHITECTURE.md`) stops at
`READY_FOR_HUMAN`: the unattended orchestrator leaves it as a draft PR and human
review/merge is required.

## Update protocol for future phase/architecture PRs

When a phase or architecture PR is merged, update this file in the same PR:

1. Bump the checkpoint date and base commit to the new `main` HEAD.
2. Update the test baseline and re-verify the protected `trades.json` hash.
3. Move completed slices from "outstanding" to the foundation/behavior sections, or to
   "current user-visible application behavior" if the slice actually changes the app.
4. Update provider capability boundaries and truthful limitations.
5. Record any roadmap/design deviation in `PHASE_2A0_DESIGN.md` and this file.
6. Re-run the full suite and confirm only intended files changed.
7. If the PR touches a protected path, it requires human review per the rule above.
