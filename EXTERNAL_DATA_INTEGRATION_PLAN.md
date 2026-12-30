# External Data Integration Plan

**Status:** Active roadmap contract  
**Owner issue:** #130  
**Baseline:** Phase 2E closed on `main` at `8cc26905009183cdd1098945c5ac82b45c789b93` after PR #129 / issue #128  
**Gate status (2026-12-27):** Gate A cleared for XIST daily through Yahoo Finance (#132, #141; PR #143). Gate B (Phase 3A) met with the offline mock (#133); no AI vendor is activated. Of Gate C the normalized news contract exists with an offline fake (#223); no source is chosen. Gates D and F not started; of Gate E only the stored crypto candles exist.  
**Execution mode:** Paper trading only

## 1. Purpose

This document defines **when** external APIs, data providers, and credentials should be connected to Trading Tool.

The core rule is:

> Do not activate an API key before the layer that consumes that provider is implemented, offline-tested, and has an explicit failure/secret-handling contract.

This avoids mixing provider/debugging problems with deterministic trading logic and prevents unnecessary subscriptions, rate-limit complexity, and secret exposure.

## 2. Permanent safety rules

- Real API keys are never committed to source, logs, state files, reports, or Git history.
- `.env` remains gitignored. `.env.example` may contain variable names only.
- Provider-specific code stays behind provider/service boundaries.
- Deterministic decision/risk core must not depend on a specific market-data or news vendor.
- Provider failures and rate limits must be explicit; no silent provider substitution.
- AI never directly mutates portfolio state or sends orders.
- Broker/exchange trading credentials are out of scope until a separately approved real-money architecture phase.
- Protected `trades.json` must not change as a side effect of provider activation.

## 3. Activation sequence

### Gate A — Market Data Activation

**Timing:** Immediately after Phase 2E closeout, before relying on Phase 3 market analysis.

The existing application already supports `TWELVE_DATA_API_KEY` for daily XIST/XNAS/XNYS equity analysis through the provider/service boundary.

Tasks:

1. Configure `TWELVE_DATA_API_KEY` locally via environment variable only.
2. Smoke-test real XIST instruments such as THYAO, ASELS, and TUPRS through canonical instrument identities.
3. Verify:
   - instrument resolution;
   - daily OHLCV normalization;
   - timestamp/timezone handling;
   - XIST session metadata;
   - candle freshness;
   - rate-limit behavior;
   - provider-error visibility;
   - no execution side effects.
4. Keep Binance/CCXT public crypto data keyless unless a future approved capability genuinely requires credentials.
5. Do not enable equity execution.

**Exit criteria:** Real daily BIST data is usable through the existing provider abstraction with explicit failure and rate-limit behavior, and no secret enters git.

### Gate B — Phase 3A AI Infrastructure

**Timing:** After Gate A smoke validation.

Phase 3A may implement provider-agnostic AI infrastructure, including typed inputs/outputs, mock provider, validation, audit metadata, timeout/retry controls, cost/latency metadata, and `DISABLED` / `SHADOW` modes.

External-data rule:

- Do not add extra market/news providers merely because Phase 3A starts.
- Use the deterministic Phase 2E replay/audit baseline.
- AI has zero execution authority.

### Gate C — News Provider

**Timing:** Before or at the beginning of Phase 3B News Analyst Shadow.

Before connecting a BIST/news API key, implement a normalized `NewsProvider` boundary.

A normalized news record should include at minimum:

- canonical instrument identity;
- provider/source identity;
- source item/article ID when available;
- headline/title;
- publication timestamp with timezone normalization;
- URL/reference;
- language;
- deterministic dedup/content hash;
- provider metadata required for auditing.

Provider selection must be based on actual BIST coverage, licensing, rate limits, reliability, and historical availability.

BIST/company news must be mapped to canonical instruments **before** AI receives it. AI shadow analysis consumes normalized/snapshotted news rather than independently inventing an evidence path.

Existing CryptoPanic/CryptoCompare crypto sentiment remains legacy behavior until intentionally migrated.

**Exit criteria:** Approved-market news can be fetched, normalized, deduplicated, timestamped, mapped to canonical instruments, and snapshotted independently of AI.

### Gate D — Fundamentals & Corporate Events

**Timing:** Phase 3C or only when a market-analyst contract explicitly consumes them.

Potential inputs:

- financial statements and ratios;
- earnings/report dates;
- dividends;
- splits;
- capital actions;
- corporate events/disclosures.

Rules:

1. Prefer the existing market-data provider if coverage and quality are sufficient.
2. Add another provider only for a demonstrated gap.
3. Normalize timestamps and canonical instrument identity.
4. Provider data may not directly mutate portfolio or execution state.

### Gate E — Historical Replay Data

**Timing:** Mandatory before Phase 4 evaluation.

Before controlled AI authority experiments, verify historical sources support point-in-time evaluation.

Assess:

- OHLCV history depth and adjustment policy;
- historical news availability and publication timestamps;
- corporate-action history;
- symbol changes and survivorship concerns;
- provider licensing/export restrictions.

Paid historical subscriptions should be considered here, not prematurely.

**Exit criteria:** Deterministic baseline and AI shadow outputs can be compared on a defined historical window without look-ahead contamination.

### Gate F — Macro / Economic Events

**Timing:** Only when an approved Phase 3/4 feature consumes the data.

Potential sources include TCMB/Fed/ECB decisions, CPI, FX, and economic calendars.

Do not add this provider category simply for future possibility.

## 4. Credentials intentionally excluded

Do not add under this roadmap:

- broker credentials;
- Binance trading keys;
- BIST order-routing credentials;
- withdrawal permissions;
- any real-money execution credential.

Real-money trading requires a separate security, permissions, reconciliation, and execution architecture phase.

## 5. Secret-management contract

- Real keys: environment variables or local secret store only.
- Never include secret values in exceptions, repr output, debug logs, screenshots, audit JSON, or generated reports.
- Provider health may expose only states such as `configured`, `unconfigured`, `rate_limited`, and `error`.
- Future CI secret usage requires separate explicit approval and must remain non-trading scoped.

Known variables at this checkpoint:

- `TWELVE_DATA_API_KEY` — Gate A market-data activation.
- `CRYPTOPANIC_API_TOKEN` — optional legacy crypto-news token; not a BIST-news design substitute.
- `APCA_API_KEY_ID`, `APCA_API_SECRET_KEY` — Gate E, the free US prices of the US stock test (#257). They belong to a paper-only account that cannot hold money or send a real order, and the program sends them to the data address only.

Future provider variable names are added only by the issue/PR that introduces the corresponding normalized provider boundary.

## 6. Phase dependency

```text
Phase 2E CLOSED
      ↓
Gate A — real market-data activation
      ↓
Phase 3A — AI infrastructure / shadow foundation
      ↓
Gate C — normalized news provider
      ↓
Phase 3B — News Analyst SHADOW
      ↓
Gate D — fundamentals/events only if required
      ↓
Phase 3C / 3D
      ↓
Gate E — historical replay data
      ↓
Phase 4 — historical evaluation
      ↓
Phase 5 — controlled SHADOW → VETO_ONLY → ASSISTED experiments
```

`ENFORCED` or real-money authority requires a separate safety review and is not authorized by this roadmap.

## 7. Operating rule for future coding agents

Before adding any external provider or API key:

1. Read `ARCHITECTURE.md`, `PROJECT_STATUS.md`, and this document.
2. Identify the active gate.
3. Confirm the consuming normalized interface already exists or is the explicit scope of the issue.
4. Add offline tests before live credentials.
5. Keep all real secrets outside git.
6. Smoke-test live connectivity only after offline validation.
7. Record rate limits, capability boundaries, and failure semantics in the provider documentation.
8. Do not silently expand execution authority.
