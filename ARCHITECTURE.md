# Trading Tool Architecture and Roadmap

**Status:** Active architectural contract
**Current stage:** Phase 1 complete; Phase 2A pending
**Phase 1 completion checkpoint:** `f7faaa8f11888b1e84faaf749ba84022864da2b1`
**Phase 1 baseline:** 299 tests passing
**Execution mode:** Paper trading only
**Planned first AI provider:** DeepSeek
**Primary product direction:** Provider-agnostic multi-market analysis and decision platform

---

## 1. Purpose

This document is the persistent architectural contract for developers and coding agents.

Before modifying the project:

1. Read this file.
2. Read `BUGS.md`.
3. Inspect `git status` and recent commits.
4. Run the complete test suite.
5. Confirm the exact approved phase.
6. Inspect only the modules relevant to that phase.
7. Do not implement later phases.
8. Do not reinterpret old completed phases as pending work.

This document exists to prevent:

* Scope creep.
* Silent behavior changes.
* Repeating completed work in new coding-agent sessions.
* Tight coupling between data providers, trading logic, AI, execution, UI and persistence.
* Hard-coding the product around Binance or a fixed cryptocurrency watchlist.
* Language-model output bypassing deterministic financial controls.
* Premature provider, microservice or agent abstraction.
* Architectural rewrites without measurable product benefit.

When an ad-hoc implementation plan conflicts with this document, stop and request approval.

---

## 2. Product Vision

Trading Tool is evolving from a fixed Binance cryptocurrency watchlist scanner into a:

> **Provider-agnostic, multi-market market-intelligence, scanning, paper-trading and decision platform.**

The long-term platform should be capable of analyzing:

* Cryptocurrency markets.
* BIST equities.
* US equities.
* ETFs and indices where supported.
* Additional market classes when a suitable provider and product requirement exist.

The architecture must not impose an artificial limit such as the current small hard-coded watchlist.

However:

> “Access to many instruments” and “continuously scan every instrument” are different requirements.

The platform must therefore distinguish:

```text
On-demand instrument access
        vs.
Bounded universe scanning
```

A user may eventually search and open a chart for a very large universe of supported instruments.

Automated scanners must operate on explicitly selected, resource-bounded universes because providers impose:

* Rate limits.
* Historical-data limits.
* Subscription limits.
* Licensing constraints.
* Market-session constraints.
* Concurrency limits.
* Request-cost constraints.

The intended high-level system is:

```text
Instrument discovery / watchlists / scan universes
                    ↓
          Market-data provider layer
                    ↓
       Canonical instrument resolution
                    ↓
        Normalized market-data model
                    ↓
       Deterministic feature generation
                    ↓
      Deterministic candidate generation
                    ↓
       Deterministic risk calculations
                    ↓
          Baseline decision policy
                 ↙      ↘
       execution       AI shadow analysis
           ↓                 ↓
      paper state       audit/evaluation
                 \      /
                outcome
```

Later assisted modes may allow validated AI analysis to become a bounded input to decision policy.

AI is never the owner of:

* Portfolio accounting.
* Position mutation.
* Final authoritative risk arithmetic.
* Provider data normalization.
* Persistence integrity.
* Hard exposure limits.
* Direct order execution.

---

## 3. Architectural Principles

### 3.1 Provider independence

Core trading logic must not depend on Binance, `ccxt`, a particular stock-data API or an AI vendor.

Provider-specific behavior belongs behind explicit adapters.

### 3.2 Canonical instruments

Core logic must not treat raw provider tickers as permanent identity.

Examples such as:

```text
BTC/USDT
THYAO
AAPL
```

are display/provider symbols, not sufficiently robust universal identifiers.

The future domain model must be able to distinguish:

```text
asset class
exchange
provider
provider symbol
quote currency
timezone
market session
market type
```

### 3.3 Normalized market data

Indicators and strategies must consume normalized data rather than provider-specific responses.

The minimum OHLCV contract remains:

```text
timestamp
open
high
low
close
volume
```

Provider-specific metadata must not leak into indicator formulas.

### 3.4 Determinism before AI authority

AI must be built on:

* Correct data.
* Explicit snapshots.
* Stable deterministic features.
* Auditable baseline decisions.
* Deterministic risk constraints.

AI must not become a shortcut around incomplete deterministic infrastructure.

### 3.5 Measured complexity

Do not create:

* Empty provider adapters.
* Abstract factories without real implementations.
* Generic repositories with no concrete need.
* Distributed services.
* Message buses.
* Vector databases.
* Agent swarms.

Every abstraction must solve an existing or immediately approved requirement.

---

## 4. Absolute Safety Rules

* AI must never directly mutate portfolio state.
* AI must never directly open, close or resize a position.
* AI must never perform authoritative accounting.
* AI must not invent unrestricted Stop-Loss or Take-Profit levels.
* AI must not bypass deterministic risk constraints.
* Invalid or unavailable AI output must never become approval.
* AI-dependent execution modes must fail closed.
* Shadow-mode AI failure must be visible and persisted but must not interrupt baseline paper trading.
* Market-data provider failure must be explicit; provider substitution must never silently change instrument identity.
* Data from different markets/providers must never be silently mixed.
* Real-money trading is outside scope until separately designed and approved.
* Outputs must not be presented as certainty or financial advice.
* Secrets must never be stored in source, logs, state files or reports.

---

## 5. Current Product Behavior

At the Phase 1 completion checkpoint, the application:

* Fetches Binance public OHLCV through `ccxt`.
* Uses Binance spot OHLCV as the current default source.
* Uses a small hard-coded cryptocurrency watchlist.
* Supports BTC, ETH, SOL, BNB, XRP, ADA and DOT against USDT.
* Supports 15m, 1h, 4h and 1d.
* Calculates RSI, MACD and SMA200.
* Generates LONG and SHORT entry and exit signals.
* Evaluates strategy signals on the last completed candle.
* Uses latest polled price for SL/TP monitoring.
* Uses Fear & Greed plus keyword-scored headlines as a heuristic sentiment filter.
* Runs a shared-cash paper portfolio.
* Allows multiple symbols but one open position per symbol.
* Persists trade state in `trades.json`.
* Supports legacy trade state.
* Provides CLI.
* Provides Streamlit UI.
* Provides terminal display.
* Provides Markdown/CSV reporting.
* Does not place real orders.

These describe current behavior, not future architectural limits.

In particular:

> The existing hard-coded cryptocurrency watchlist is a temporary default universe, not the intended permanent product boundary.

---

## 6. Intentional Simulation Assumptions

Current behavior intentionally omits:

* Leverage beyond implicit 1x exposure.
* Liquidation.
* Maintenance margin.
* Funding.
* Trading fees.
* Slippage.
* Bid/ask spread.
* Partial fills.
* Real order-book execution.
* Tick-level stops.
* Correlation-aware sizing.
* Dynamic volatility-based SL/TP.

Other assumptions:

* Position losses are floored at allocated margin.
* Fixed allocation per trade.
* Fixed percentage SL/TP.
* Spot OHLCV is used while SHORT positions are simulated.
* No same-symbol hedge mode.
* Paper trading only.

These assumptions must only change in explicitly approved phases.

---

## 7. Phase 1 — Completed Modularization

Phase 1 was structural.

Its contract was:

* Preserve behavior.
* Extract cohesive modules.
* Preserve compatibility through `app.py`.
* Do not fix known bugs.
* Do not redesign formulas.
* Do not change persistence.
* Do not add AI.
* Do not add new markets.

Phase 1 is now complete.

### Phase 0 — Characterization baseline

Completed:

* Project-local virtual environment.
* `pytest` and `pytest-cov`.
* Deterministic characterization suite.
* Offline mocks and fixtures.
* `BUGS.md`.
* Initial behavior characterization.

### Phase 1A — Config and models

Created:

```text
trade_tool/config.py
trade_tool/models.py
```

Moved:

* `StrategyConfig`
* Constants.
* `sentiment_label`
* `TradeRecord`
* `PositionRecord`
* `Portfolio`

### Phase 1B — Indicators and signals

Created:

```text
trade_tool/indicators.py
trade_tool/signals.py
```

Moved:

* `TechnicalIndicators`
* `SignalGenerator`
* `get_confirmed_row`
* `get_live_row`

### Phase 1C — Execution

Created:

```text
trade_tool/execution.py
```

Moved:

* `TradeExecutor`
* Current embedded persistence.
* Position opening/closing.
* LONG/SHORT accounting.
* SL/TP.
* Reset.
* Trade logging.

### Phase 1D1 — Market data and sentiment

Created:

```text
trade_tool/market_data.py
trade_tool/sentiment.py
```

Moved:

* `DataFetcher`
* `SentimentAnalyzer`
* `gather_sentiment`

### Phase 1D2 — Reporting and display

Created:

```text
trade_tool/reporting.py
trade_tool/display.py
```

Moved:

* EOD report generation.
* Position post-mortem.
* Markdown export.
* CSV export.
* Terminal radar rendering.
* Terminal report rendering.

### Phase 1D3 — Pipeline

Created:

```text
trade_tool/pipeline.py
```

Moved:

* `compute_signals`
* `run_scan`
* `evaluate_and_trade_symbol`
* `evaluate_and_trade_all`

### Phase 1D4A — CLI

Created:

```text
trade_tool/cli.py
```

Moved:

* `run_cli`

### Phase 1D4B — Streamlit

Created:

```text
trade_tool/streamlit_app.py
```

Moved:

* `run_streamlit_app`

Phase 1 completion checkpoint:

```text
f7faaa8f11888b1e84faaf749ba84022864da2b1
```

Baseline:

```text
299 tests passing
```

`app.py` is now a thin entry-point and backward-compatibility layer.

Phase 1 must not be reopened unless a verified regression from the refactor is found.

---

## 8. Current Repository Structure

Conceptually:

```text
trading-tool/
├── app.py
├── ARCHITECTURE.md
├── BUGS.md
├── requirements-dev.txt
├── trades.json
├── trade_tool/
│   ├── __init__.py
│   ├── config.py
│   ├── models.py
│   ├── market_data.py
│   ├── sentiment.py
│   ├── indicators.py
│   ├── signals.py
│   ├── execution.py
│   ├── reporting.py
│   ├── display.py
│   ├── pipeline.py
│   ├── cli.py
│   └── streamlit_app.py
└── tests/
    ├── conftest.py
    ├── test_indicators.py
    ├── test_signals.py
    ├── test_portfolio.py
    ├── test_execution.py
    ├── test_persistence.py
    ├── test_pipeline.py
    ├── test_sentiment.py
    ├── test_market_data.py
    ├── test_eod_report.py
    ├── test_display.py
    ├── test_cli.py
    ├── test_streamlit_app.py
    └── test_imports.py
```

Exact repository contents must be inspected before every implementation phase.

This document must not be used as a substitute for `git status` or repository inspection.

---

## 9. Dependency Direction

Current/future preferred direction:

```text
config / domain models
          ↓
instrument identity and provider contracts
          ↓
market-data adapters
          ↓
normalized market data
          ↓
indicators / deterministic features
          ↓
signals / candidate generation
          ↓
deterministic risk
          ↓
baseline decision policy
       ↙            ↘
 execution        AI analysis
       ↓              ↓
 trade state       AI audit store
       \              /
        outcome evaluation
               ↓
       CLI / Streamlit
```

Important distinction:

```text
MarketDataProvider != AIProvider
```

They are separate boundaries.

Constraints:

* Risk must not import concrete AI providers.
* Execution must not import AI.
* Domain models must not import UI.
* Indicators must not know market-data providers.
* Signals must not know UI.
* Provider adapters must not import execution.
* UI must not own financial business logic.
* AI providers must not mutate trading state.
* `app.py` remains a thin entry point.
* Circular imports are prohibited.

---

## 10. Multi-Market Domain Direction

The future platform must introduce a canonical instrument identity.

Illustrative direction:

```text
Instrument
├── canonical_id
├── symbol
├── display_name
├── asset_class
├── exchange
├── currency
├── timezone
├── market_type
├── provider
└── provider_symbol
```

Example conceptually:

```text
crypto:BINANCE:BTC-USDT
equity:BIST:THYAO
equity:NASDAQ:AAPL
```

Exact schema is a Phase 2A design decision.

Do not blindly hard-code these examples.

### Required future metadata

As applicable:

* Asset class.
* Exchange.
* Trading currency.
* Quote currency.
* Provider symbol.
* Timezone.
* Market session.
* Price precision.
* Volume semantics.
* 24/7 versus session-based trading.
* Adjustment policy.
* Supported timeframes.
* Data freshness.

### Asset classes

Initial architecture should permit at least:

```text
CRYPTO
EQUITY
ETF
INDEX
```

Additional classes should be added only when required.

---

## 11. Market-Data Provider Contract

The system must move away from:

```text
DataFetcher("binance")
```

as a permanent core assumption.

Future direction:

```text
MarketDataProvider
├── search instruments
├── resolve instrument
├── fetch OHLCV
├── report supported timeframes
├── report capabilities
└── expose provider health/freshness metadata
```

The first concrete adapter remains based on current `ccxt` crypto behavior.

Conceptual structure:

```text
trade_tool/
└── market_data/
    ├── models/contracts
    ├── service/router
    └── providers/
        └── ccxt_crypto
```

Exact package boundaries must be decided during Phase 2A.

Do not create empty equity, forex or additional crypto adapters in advance.

---

## 12. Instrument Discovery and Watchlists

The current hard-coded `WATCHLIST` must eventually become a default rather than the authoritative instrument universe.

Future concepts:

```text
DEFAULT_WATCHLIST
user watchlists
scan universes
instrument search
manual chart lookup
```

A user should eventually be able to:

* Search for a supported instrument.
* Open its chart without editing source code.
* Add/remove it from a watchlist.
* Maintain multiple watchlists.
* Select an automated scan universe.
* Scan BIST, US equities or crypto subsets.

Watchlists and instrument metadata must not be silently stored inside `trades.json`.

Trade state and user market-selection state are different concerns.

---

## 13. On-Demand Access vs Universe Scanning

### On-demand access

Purpose:

* User searches for a symbol.
* Data is fetched only for the requested instrument.
* Broad provider-supported coverage is acceptable.

### Universe scanning

Purpose:

* Automatically evaluate many instruments.

Potential universes:

```text
User watchlist
BIST 30
BIST 100
NASDAQ 100
S&P 500
selected crypto universe
liquidity-filtered crypto universe
```

Universe scans must account for:

* Provider rate limits.
* Session hours.
* Caching.
* Batch size.
* Concurrency.
* Data freshness.
* Request cost.
* Provider terms.

The application must never imply that “unlimited searchable symbols” means “unlimited free continuous scanning.”

---

## 14. Equity-Specific Requirements

Equity markets differ materially from crypto.

Future equity support must explicitly address:

* Trading sessions.
* Market holidays.
* Exchange timezone.
* Pre-market/after-hours policy.
* Corporate actions.
* Stock splits.
* Dividends.
* Adjusted versus unadjusted OHLCV.
* Currency.
* Duplicate tickers across exchanges.
* Delistings.
* Provider symbol mapping.

A ticker string alone must never become permanent identity.

The policy for adjusted prices must be documented before equity indicators affect decisions.

---

## 15. Known Bugs and Limitations

`BUGS.md` remains canonical.

Important known items include:

### Wrong top-level JSON type

A valid JSON list can reach `.get()` and raise an uncaught `AttributeError`.

### RSI zero-denominator behavior

Current RSI behavior may produce 50 during one-directional periods.

### Partial SMA200

`min_periods=1` produces values before a full 200-candle window exists.

### One-shot-per-candle behavior

`last_processed_ts` advances after neutral, blocked and failed decisions.

Same-candle retry does not occur.

### Streamlit cache semantics

Config hashing behavior may permit stale calculations until TTL expiry.

### Keyword sentiment limitations

Current heuristic cannot adequately model:

* Negation.
* Source quality.
* Duplicate stories.
* Article content.
* Causality.
* Priced-in effects.

### EOD scope

Current End-of-Day report covers persisted history rather than a true selected day/session.

### Concurrent state writers

CLI and Streamlit may overwrite each other's `trades.json` state.

### Legacy position IDs

Legacy files may create ID collision risk.

### Temporary files/backups

Stale temporary-state behavior and backup naming remain limited.

These items must not be accidentally “fixed” as part of unrelated architecture work.

---

# PART II — FORWARD ROADMAP

## 16. Phase 2A — Multi-Market Data Foundation

This is the immediate next major phase.

Objective:

> Remove the fixed Binance/watchlist architecture as a permanent product limitation without changing trading strategy semantics yet.

Phase 2A must itself be divided into small subphases.

---

### Phase 2A0 — Multi-Market Contract

Architecture/design only.

Decide and document:

* Canonical `Instrument`.
* `AssetClass`.
* `MarketType`.
* Exchange identity.
* Provider identity.
* Provider capabilities.
* Normalized OHLCV contract.
* Timeframe representation.
* Timestamp/timezone policy.
* Instrument search contract.
* Provider-routing contract.
* Data freshness metadata.
* Error semantics.

No provider migration should begin until this contract is approved.

No AI work.

No trading behavior changes.

---

### Phase 2A1 — Instrument Domain

Implement the minimum required domain structures.

Potential additions:

```text
Instrument
AssetClass
MarketType
ProviderInstrument
MarketDataRequest
MarketDataResult
```

Exact classes must follow the approved 2A0 design.

Requirements:

* Provider symbols remain provider-specific.
* Canonical IDs remain stable.
* Existing `BTC/USDT` behavior remains compatible.
* No strategy change.

---

### Phase 2A2 — Market-Data Provider Boundary

Introduce the smallest practical provider abstraction.

Move current CCXT behavior behind the new contract.

Requirements:

* Existing Binance behavior must remain characterized.
* Existing data output must remain equivalent.
* No second provider is required merely to justify the abstraction.
* No provider factory theatre.
* Provider failures remain explicit.

Current CCXT implementation becomes the reference compatibility adapter.

---

### Phase 2A3 — Dynamic Instrument Selection

Remove hard-coded `WATCHLIST` as the only user-facing universe.

Introduce:

* Search.
* Selected instruments.
* Default watchlist.
* Explicit scan universe.

The existing watchlist may remain as:

```text
DEFAULT_WATCHLIST
```

but must no longer define the maximum product universe.

Do not combine trading state and watchlist state.

---

### Phase 2A4 — Market Sessions and Capabilities

Introduce market capability metadata.

Support distinctions such as:

```text
24/7
session-based
```

Add:

* Timezone awareness.
* Exchange-session awareness.
* Provider-supported timeframe awareness.
* Freshness metadata.

Do not silently fabricate missing candles.

---

### Phase 2A5 — First Equity Provider

Select one equity-data provider only after evaluating:

* BIST coverage.
* US equity coverage.
* Historical depth.
* Intraday availability.
* Rate limits.
* Licensing/terms.
* Reliability.
* Adjusted prices.
* Cost.

The provider selection is a product/technical decision and must be documented.

Then implement one real adapter.

Priority markets:

1. BIST.
2. Major US equities.

Do not add multiple providers until required.

---

### Phase 2A6 — Multi-Market Characterization

Before allowing equity data into trading decisions:

Test:

* Symbol resolution.
* Timezones.
* Sessions.
* OHLCV normalization.
* Missing data.
* Provider errors.
* Adjusted/unadjusted policy.
* Cross-provider symbol collision.
* Timeframe capabilities.
* Crypto backward compatibility.

Phase 2A ends when market-data consumers can receive provider-independent normalized data.

---

## 17. Phase 2B — Correctness and Technical Debt

After the multi-market foundation is stable, correct known deterministic problems.

Each correction requires:

* Before-test.
* Focused implementation.
* After-test.
* Separate logical commit.

### 2B1 — Indicator correctness

* Correct RSI zero-loss/zero-gain behavior.
* Define warm-up semantics.
* Correct/gate SMA200 before sufficient history.
* Measure change in candidate frequency.

### 2B2 — Persistence correctness

* Handle wrong top-level JSON structures.
* Prevent legacy ID collisions.
* Improve backup precision.
* Define stale `.tmp` behavior.

### 2B3 — Pipeline semantics

Decide retry semantics for:

* Insufficient cash.
* Position capacity.
* Sentiment veto.
* Temporary failures.
* Neutral decisions.

### 2B4 — Reporting semantics

Define:

```text
session report
daily report
date-range report
full-history report
```

### 2B5 — Streamlit correctness

Address:

* Cache/config hashing.
* Session-state semantics.
* Rerun behavior.
* Data freshness indicators.

### 2B6 — Concurrent state safety

Decide how CLI and Streamlit coordinate trade state.

Do not introduce a large persistence platform unless required.

---

## 18. Phase 2C — Deterministic Feature and Scanner Layer

Objective:

> Produce rich, provider-independent deterministic market snapshots and scalable candidate discovery.

Potential features:

* ATR.
* ATR percentage.
* SMA slope.
* EMA context.
* Relative volume.
* Average volume.
* Realized volatility.
* Recent returns.
* Swing highs/lows.
* Support/resistance candidates.
* Trend strength.
* Market structure.
* Multi-timeframe context.
* Benchmark-relative movement.
* Market-relative movement.
* Data freshness.

For crypto derivatives later:

* Futures OHLCV.
* Funding.
* Open interest.
* Mark price.

Every feature must document:

* Purpose.
* Formula.
* Input source.
* Failure mode.
* Warm-up.
* Freshness.
* Tests.
* Whether it affects decisions.

New features should initially remain observational where practical.

### Scanner architecture

The scanner should evolve from:

```text
for every hard-coded WATCHLIST symbol
```

toward:

```text
selected universe
    ↓
cheap deterministic pre-filter
    ↓
feature calculation
    ↓
candidate generation
    ↓
ranking
```

Do not run expensive AI analysis across the entire raw universe.

---

## 19. Phase 2D — Deterministic Risk Engine

Before AI can influence decisions, build deterministic risk infrastructure.

Potential inputs:

* Maximum risk per trade.
* Portfolio equity.
* Total exposure.
* Long/short exposure.
* Daily loss.
* Drawdown.
* Asset/sector concentration.
* Correlated exposure.
* ATR.
* Structure.
* Minimum stop distance.
* Maximum stop distance.
* Minimum risk/reward.
* Data freshness.
* Event risk flags.

Potential outputs:

```text
ALLOW
REDUCE
BLOCK
```

plus deterministic:

* Position size.
* Maximum risk.
* Stop-distance bounds.
* Exposure impact.
* Reason codes.

Risk must not import AI.

AI may later consume risk output.

---

## 20. Phase 2E — Deterministic Decision Engine

Current symbol iteration order must eventually stop being the implicit portfolio allocator.

Future flow:

```text
universe
   ↓
candidates
   ↓
candidate scores
   ↓
portfolio constraints
   ↓
deterministic ranking
   ↓
risk approval
   ↓
decision
```

Objectives:

* Separate candidate generation from execution.
* Evaluate multiple opportunities before spending shared cash.
* Remove accidental dictionary-order portfolio priority.
* Produce explicit decision records.
* Make baseline decisions replayable.

AI still has no authority in this phase.

---

# PART III — AI ROADMAP

## 21. AI Responsibilities

### News analyst

Determine:

* Instrument relevance.
* Freshness.
* Duplication.
* Source credibility.
* Confirmed/speculative status.
* Sentiment.
* Uncertainty.
* Impact horizon.
* Price/volume/volatility reaction.
* Market-wide versus instrument-specific move.
* Whether reaction predates publication.
* Whether information appears priced in.

Allowed suggestion:

```text
BLOCK_LONG
BLOCK_SHORT
REDUCE_CONFIDENCE
INCREASE_RISK
NO_EFFECT
INSUFFICIENT_DATA
```

News alone must never create an unconditional trade.

### Market analyst

Consume an immutable deterministic snapshot.

Potential inputs:

* Canonical instrument.
* Asset class.
* Exchange.
* Market type.
* Price.
* Timeframe.
* Multi-timeframe indicators.
* ATR/volatility.
* Volume.
* Trend.
* Structure.
* Benchmark context.
* News analysis.
* Portfolio context.
* Baseline candidate.
* Deterministic risk result.

Allowed output:

```text
APPROVE
WATCH
REJECT
INSUFFICIENT_DATA
```

Include:

* Direction.
* Confidence.
* Horizon.
* Bull case.
* Bear case.
* Invalidation.
* Contradictions.
* Missing data.
* Reason codes.

### Risk analyst

AI may classify or suggest:

* Event-risk regime.
* Confidence reduction.
* Size reduction.
* Trade block.
* Bounded ATR multiplier.
* Minimum risk/reward preference.

AI must not calculate unrestricted final authoritative risk levels.

### Post-trade reviewer

Evaluate:

* Technical validity.
* News interpretation.
* Baseline decision.
* AI decision.
* Risk decision.
* Entry timing.
* Exit timing.
* Market regime.
* Confidence calibration.
* Process versus luck.

Profit does not automatically mean a good decision.

Loss does not automatically mean a bad decision.

---

## 22. Phase 3A — AI Infrastructure and Shadow Foundation

Initial future package:

```text
trade_tool/ai/
├── schemas.py
├── provider.py
├── prompts.py
├── service.py
├── mock_provider.py
└── deepseek_provider.py
```

Do not create adapters for providers not being used.

Required:

* Typed input/output.
* Provider independence.
* Structured-output validation.
* Mock provider.
* Offline tests.
* Timeouts.
* Retry policy.
* Token accounting.
* Cache accounting.
* Latency.
* Cost metadata.
* Environment-based secrets.
* Prompt version.
* Model version.

Initially implement only:

```text
DISABLED
SHADOW
```

---

## 23. AI Modes

Planned:

```text
DISABLED
SHADOW
VETO_ONLY
ASSISTED
ENFORCED
```

Initial:

```text
DISABLED
SHADOW
```

### Shadow-mode timing

```text
1. Build deterministic immutable snapshot.
2. Produce baseline candidate/decision.
3. Produce deterministic risk result.
4. Persist baseline decision.
5. Run shadow AI against the same snapshot.
6. Execute baseline behavior unchanged.
7. Persist AI output separately.
8. Link eventual outcome.
```

Shadow AI failure:

* Must be recorded.
* Must be visible.
* Must not interrupt baseline paper trading.

---

## 24. Phase 3B — AI News Analyst Shadow Mode

Introduce AI news analysis.

Compare against:

* Current keyword sentiment.
* Price reaction.
* Future realized outcomes.

Measure:

* Relevance accuracy.
* Duplicate handling.
* Direction calibration.
* Confidence calibration.
* Latency.
* Cost.
* Failure rate.

No trading authority.

---

## 25. Phase 3C — AI Market Analyst Shadow Mode

Run market analyst only on deterministic candidates or explicit user requests.

Do not send the entire market universe to the LLM.

Measure:

* Baseline agreement.
* False approval.
* False veto.
* Confidence.
* Candidate ranking usefulness.
* Cost per candidate.

No trading authority.

---

## 26. Phase 3D — AI Post-Trade Reviewer

Add AI review beside deterministic reporting.

Persist:

* Snapshot.
* Baseline reasoning.
* AI reasoning.
* Actual outcome.
* Evaluation.

Do not replace deterministic reports.

---

# PART IV — EVALUATION AND AUTHORITY

## 27. Phase 4 — Historical Replay and Evaluation

Mandatory before AI authority.

Replay must:

* Be candle-by-candle.
* Prevent look-ahead.
* Reproduce confirmed-candle behavior.
* Reproduce portfolio accounting.
* Respect market sessions.
* Respect provider timestamps.
* Respect news publication time.
* Record baseline decisions.
* Record AI decisions.
* Record risk decisions.
* Record prompt/model versions.

Compare:

* Technical baseline.
* Baseline + heuristic sentiment.
* Baseline + deterministic features.
* Baseline + deterministic risk.
* Baseline + AI news.
* Baseline + AI market analysis.
* AI-assisted combinations.

Metrics:

* Candidate count.
* Trade count.
* Return.
* Drawdown.
* Win rate.
* Profit factor.
* Average win.
* Average loss.
* Expectancy.
* Realized risk/reward.
* Sharpe/Sortino when meaningful.
* False veto.
* False approval.
* Confidence calibration.
* Latency.
* Token use.
* Cache use.
* AI cost.
* Provider/data failure rate.

AI value requires comparative evidence.

---

## 28. Phase 5 — Controlled AI-Assisted Experiments

Only after sufficient shadow/replay evidence.

Potential progression:

```text
SHADOW
   ↓
VETO_ONLY
   ↓
ASSISTED
```

`ENFORCED` requires a separate explicit architecture and safety review.

AI-dependent decisions must fail closed.

Hard deterministic risk always remains authoritative.

---

## 29. Real-Money Trading

Real-money execution is not part of the current roadmap.

Before real-money trading can be considered, a separate architecture must address:

* Broker/exchange abstraction.
* Authentication.
* Secret storage.
* Idempotent orders.
* Reconciliation.
* Partial fills.
* Order states.
* Reduce-only semantics.
* Position modes.
* Retry safety.
* Rate limits.
* Exchange outages.
* Kill switch.
* Audit logs.
* Fees.
* Slippage.
* Funding.
* Liquidation.
* Recovery.
* Operator controls.

Paper trading remains the execution boundary until separately approved.

---

## 30. Structured AI Output

AI output must be schema validated.

Validate:

* Required fields.
* Enum values.
* Confidence range.
* Numeric bounds.
* Direction.
* Horizon.
* Contradictions.
* Missing data.
* Reason codes.
* Schema version.

Invalid output:

* Is recorded.
* Is visible.
* Never influences trading.
* May later trigger cooldown/circuit-breaker behavior.

Human-readable explanation may accompany structured output but cannot replace it.

---

## 31. Persistence Roadmap

Current:

```text
trades.json
```

continues to own current paper trade state until an explicit persistence phase changes it.

Do not silently place:

* Watchlists.
* Provider catalog data.
* AI prompts.
* AI responses.
* API secrets.

inside `trades.json`.

Future AI/evaluation persistence may use SQLite.

Potential requirements:

* WAL.
* Schema version.
* Transactions.
* Indexes.
* Immutable snapshots.
* Baseline decisions.
* AI outputs.
* Errors.
* Token/cache/cost.
* Latency.
* Outcomes.
* Model/prompt versions.
* Retention policy.

SQLite must not be introduced before there is concrete data requiring it.

---

## 32. UI Roadmap

Future Streamlit UI should distinguish:

```text
Instrument
Market/provider
Data freshness
Rule-based signal
Deterministic feature snapshot
Candidate score
Risk result
AI news opinion
AI market opinion
Final policy decision
Actual paper action
```

Future UI capabilities:

* Instrument search.
* Dynamic watchlists.
* Scan universe selection.
* Provider status.
* Market session/freshness.
* Multiple market classes.
* AI mode.
* AI provider/model.
* AI confidence.
* AI reason codes.
* Cost/tokens/latency.
* Shadow evaluation.
* Post-trade review.

Never show AI opinion as if it were executed action.

---

## 33. Testing Contract

Core tests must not require:

* Live Binance.
* Live equity provider.
* Live news.
* AI availability.
* API keys.
* Streamlit server.
* Real `trades.json`.

Future required categories:

### Market-data tests

* Provider contract.
* Instrument resolution.
* Symbol collisions.
* OHLCV normalization.
* Timezones.
* Sessions.
* Capabilities.
* Missing data.
* Provider errors.
* Rate-limit behavior where modeled.
* Crypto backward compatibility.

### Trading tests

* Indicators.
* Candidates.
* Accounting.
* Risk.
* Decision ordering.
* Persistence.
* Replay.

### AI tests

* Schema validation.
* Provider errors.
* Timeouts.
* Invalid output.
* Shadow non-interference.
* Cost metadata.
* Secret safety.

Every behavior-changing phase requires before/after characterization.

---

## 34. Development Workflow

Every mini-phase:

```text
1. Confirm clean Git state.
2. Confirm expected checkpoint.
3. Run baseline tests.
4. Read only relevant architecture/bug sections plus affected code.
5. Define exact allowed files.
6. Implement one bounded scope.
7. Run focused tests.
8. Fix focused failures.
9. Run the full suite once implementation is stable.
10. Run coverage.
11. Run compile/import checks.
12. Review diff.
13. Confirm real state files remain unchanged where relevant.
14. Produce a final report.
15. Commit one logical change only after approval.
16. Push.
17. Confirm clean working tree.
```

Avoid repeatedly running the full test suite after every tiny edit.

If a test requires repeated redesign rather than a normal bug fix, stop and identify the test-harness problem before adding more mock infrastructure.

Test code should remain simpler than production code.

---

## 35. Python Environment Contract

Always use the project-local virtual environment.

Windows:

```text
.venv\Scripts\python.exe
```

POSIX/macOS/Linux:

```text
.venv/bin/python
```

Do not rely on whichever system `python` happens to resolve first.

---

## 36. Coding-Agent Instructions

Before editing:

* Read this document.
* Read relevant sections of `BUGS.md`.
* Inspect repository and Git.
* Run baseline tests.
* State exact phase.
* State exact files allowed to change.
* Stop on scope discrepancy.

Classify findings as:

```text
Verified bug
Current behavior
Design limitation
Intentional simplification
Future feature
Product decision
```

Never assume cleaner behavior is approved behavior.

Do not fix unrelated bugs opportunistically.

Do not implement later roadmap stages.

Do not commit or push unless explicitly authorized.

---

## 37. Full Roadmap

```text
Phase 0       Characterization baseline                     COMPLETE

Phase 1A      Config/models extraction                      COMPLETE
Phase 1B      Indicators/signals extraction                 COMPLETE
Phase 1C      Execution extraction                          COMPLETE
Phase 1D1     Market-data/sentiment extraction              COMPLETE
Phase 1D2     Reporting/display extraction                  COMPLETE
Phase 1D3     Pipeline extraction                           COMPLETE
Phase 1D4A    CLI extraction                                COMPLETE
Phase 1D4B    Streamlit extraction                          COMPLETE

Phase 2A0     Multi-market contract                         NEXT
Phase 2A1     Instrument domain
Phase 2A2     Market-data provider boundary
Phase 2A3     Dynamic instrument/watchlist selection
Phase 2A4     Market sessions and provider capabilities
Phase 2A5     First equity provider
Phase 2A6     Multi-market characterization

Phase 2B      Correctness and technical-debt fixes
Phase 2C      Deterministic feature/scanner layer
Phase 2D      Deterministic risk engine
Phase 2E      Deterministic decision engine

Phase 3A      AI infrastructure + SHADOW foundation
Phase 3B      AI news analyst — SHADOW
Phase 3C      AI market analyst — SHADOW
Phase 3D      AI post-trade reviewer

Phase 4       Historical replay and comparative evaluation

Phase 5       Controlled VETO_ONLY / ASSISTED experiments
```

Real-money execution remains outside the approved roadmap.

---

## 38. Immediate Next Step

The next task is:

# Phase 2A0 — Multi-Market Data Contract

This is a design/architecture phase first.

Do not begin implementation before the contract is reviewed.

The Phase 2A0 design must answer:

1. What is the canonical `Instrument` identity?
2. Which fields belong to instrument metadata?
3. Which fields are provider-specific?
4. What is the normalized OHLCV contract?
5. How are timestamps normalized?
6. How are exchange timezones represented?
7. How are session-based versus 24/7 markets represented?
8. How are supported timeframes represented?
9. What is the provider capability model?
10. How is instrument search performed?
11. How is provider routing performed?
12. How is symbol ambiguity handled?
13. How is data freshness exposed?
14. How are provider errors classified?
15. How does current `BTC/USDT` behavior remain backward compatible?
16. How will dynamic watchlists differ from scan universes?
17. What is persisted and what remains runtime/provider metadata?
18. What tests define provider equivalence?

No production code should be changed during Phase 2A0 unless separately approved.

---

## 39. Final Principle

The platform should become broader and smarter without becoming architectural theatre.

Prefer:

* Canonical instrument identity.
* Provider-independent normalized data.
* Small cohesive modules.
* Explicit metadata.
* Deterministic arithmetic.
* One-directional dependencies.
* Bounded scanners.
* Auditability.
* Measured AI value.
* Conservative permissions.

Avoid:

* Binance-specific core logic.
* A permanent hard-coded watchlist.
* Provider-symbol identity leakage.
* Silent cross-market assumptions.
* Premature provider proliferation.
* Premature microservices.
* Unnecessary vector databases.
* Hidden behavior changes.
* AI certainty.
* An unrestricted language-model trader.

**Target:**

> A provider-agnostic multi-market paper-trading and market-intelligence platform, built on deterministic normalized data and risk controls, enhanced by structured and auditable AI analysis only after correctness, replay and shadow-mode evidence.
