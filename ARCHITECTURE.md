# Trading Tool Architecture and Roadmap

**Status:** Active architectural contract
**Current stage:** Phase 2D, Phase 2E, Gate A and Phase 3A are closed. No strategy of crypto, BIST or
US stocks has passed its test, and automatic trading is on hold. The panel for daily use is built;
a week of use by the maintainer comes next (§37, §38)
**Phase 1 completion checkpoint (historical):** `f7faaa8f11888b1e84faaf749ba84022864da2b1`
**Phase 1 baseline (historical):** 299 tests passing
**Phase 2A implementation checkpoint (historical):** `main` at `54c534a0a847d466c94450e69d78d73299460b37` (2026-08-16), 1544 tests passing
**Execution mode:** Paper trading only
**First AI provider:** open decision (the original plan named DeepSeek; no vendor adapter exists)
**Primary product direction:** Provider-agnostic multi-market analysis and decision platform

> **Operational status facts** (test baseline, protected `trades.json` hash, provider scope, automation state) are maintained in [`PROJECT_STATUS.md`](PROJECT_STATUS.md). This document is the long-lived architectural contract and changes only on architecture-relevant decisions.

---

## 1. Purpose

This document is the persistent architectural contract for developers and coding agents.

Before modifying the project:

1. Read this file.
2. Read `BUGS.md`.
3. Inspect `git status` and recent commits.
4. Select and run baseline validation under the testing policy in `AGENTS.md`; Phase 3+ full-suite execution is risk-triggered.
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

The domain model must be able to distinguish (implemented in `trade_tool/instruments.py` — see §10):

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

## 5. Product Behavior — Application vs Foundation

### 5.1 Phase 1 completion checkpoint (historical)

At the Phase 1 completion checkpoint (`f7faaa8`), the application:

* Fetched Binance public OHLCV through `ccxt`.
* Used Binance spot OHLCV as the current default source.
* Used a small hard-coded cryptocurrency watchlist.
* Supported BTC, ETH, SOL, BNB, XRP, ADA and DOT against USDT.
* Supported 15m, 1h, 4h and 1d.
* Calculated RSI, MACD and SMA200.
* Generated LONG and SHORT entry and exit signals.
* Evaluated strategy signals on the last completed candle.
* Used latest polled price for SL/TP monitoring.
* Used Fear & Greed plus keyword-scored headlines as a heuristic sentiment filter.
* Ran a shared-cash paper portfolio.
* Allowed multiple symbols but one open position per symbol.
* Persisted trade state in `trades.json`.
* Supported legacy trade state.
* Provided CLI.
* Provided Streamlit UI.
* Provided terminal display.
* Provided Markdown/CSV reporting.
* Did not place real orders.

These described current behavior at that checkpoint, not future architectural limits.

### 5.2 Current application behavior

The crypto path is the only one that manages paper positions. It runs the Financial Phase 1
strategy (parameters in [`PROJECT_STATUS.md`](PROJECT_STATUS.md)), which is retired since
2026-12-27 (DEC-1). Its entry signals are shown and audited but refused
(`CRYPTO_ENTRIES_ENABLED`, #202), so no new position opens, and open positions run until their
stop:

* The CLI and the Streamlit crypto panel scan the fixed 8-symbol `WATCHLIST` (BTC, ETH,
  SOL, XRP, DOGE, ADA, AVAX and LINK against USDT) through the ccxt compatibility path
  (`DataFetcher("binance")` behind `CcxtCryptoProvider`, routed through
  `MarketDataService` with `DEFAULT_ROUTE_POLICY`; only the `CCXT_BINANCE` provider is
  registered).
* Entry signals need a closed 1H candle beyond the previous 20-candle high (LONG) or low
  (SHORT), on the right side of EMA200, with ADX14 above 20, in the direction the BTC
  EMA100/EMA400 regime allows. A neutral or unknown regime, or any other timeframe,
  gives none.
* Exits use an initial 2x ATR14 stop and a 2.5x ATR14 trailing stop. There is no fixed
  take-profit by default.
* Entries that compete on one candle are ranked by breakout freshness, then volume, then
  a fixed liquidity order (§20).
* The sentiment score is recorded. It blocks entries only when the user turns the veto on.
* The paper portfolio is one shared cash balance persisted in `trades.json`.

RSI, MACD and SMA200 signals remain the strategy of the analysis-only daily paths below.

The current application also provides provider-routed, analysis-only multi-market
daily workflows:

* Streamlit supports explicit EQUITY search, direct selected-result analysis,
  canonical-ID watchlist management, bounded session-local watchlist selection and
  daily analysis for supported XIST/XNAS/XNYS instruments.
* The CLI supports explicit equity search, one-instrument daily analysis,
  canonical-ID watchlist list/add/remove, and watchlist daily scanning.
* CLI and Streamlit expose a bounded unified crypto+equity daily candidate-ranking
  workflow. Equity and unified workflows remain analysis-only.
* `run_instrument_scan` and the unified scan preserve per-instrument error isolation,
  canonical identity and deterministic resource bounds.
* Equity search/data-fetch workflows require an environment-supplied
  `TWELVE_DATA_API_KEY`, except XIST analysis on the command line with
  `--equity-provider yahoo`. They compose their provider/service route explicitly; there is
  no silent provider fallback. Local watchlist list/add/remove operations do not fetch.
* Watchlist state remains in `watchlist.json`; equity analysis does not invoke
  sentiment or execution and never writes `trades.json`.

No equity execution, equity sentiment, intraday equities, ETF/INDEX selection, or
IPO-calendar coverage exists anywhere. Real-money execution remains unavailable;
paper trading only.

### 5.3 Implemented deterministic layers and boundaries

The following foundation and deterministic layers are implemented (current details,
test evidence and truthful capability boundaries live in
[`PROJECT_STATUS.md`](PROJECT_STATUS.md)):

* Canonical instrument domain (`trade_tool/instruments.py`).
* Market-data provider contract (`trade_tool/market_data/provider.py`).
* CCXT/Binance adapter (`trade_tool/market_data/providers/ccxt_crypto.py`).
* Deterministic `RoutePolicy` / `MarketDataService` (`trade_tool/market_data/service.py`).
* Service-level instrument search (`MarketDataService.search_instruments`, 2A7A).
* Canonical-ID watchlist persistence (`trade_tool/watchlists.py`, `WatchlistStore`,
  2A7B; hardening `340769a`).
* Canonical Instrument analysis scan (`run_instrument_scan` in
  `trade_tool/pipeline.py`, 2A7C).
* Fail-closed canonical-ID resolver (`instrument_from_canonical_id` in
  `trade_tool/instruments.py`, 2A8A).
* Application market-data composition (`build_application_market_data_service` in
  `trade_tool/market_data/bootstrap.py`, 2A8B).
* 24/7 timing/freshness utilities (`trade_tool/market_data/timing.py`) and conservative
  equity session metadata (`trade_tool/market_data/sessions.py`).
* Twelve Data daily equity adapter (`trade_tool/market_data/providers/twelve_data.py`).
* Offline multi-market characterization through Phase 2A6B.
* Deterministic volatility/volume/trend features and bounded candidate ranking
  (`trade_tool/scanner.py`).
* Deterministic ATR-based sizing, portfolio constraints, precision handling and
  execution gating (`trade_tool/risk/` and `trade_tool/stops.py`).
* Deterministic decision planning, runtime reconciliation and a separate decision
  audit store (`trade_tool/decision/`; see §20).

Search, watchlist persistence, the analysis scan and the canonical-ID resolver are
wired through the explicit Streamlit and CLI workflows in §5.2. This does not close
the original Phase 2A deferrals: authoritative holiday/half-day calendars, intraday
equity data and ETF/INDEX application support remain unavailable.

In particular:

> The existing hard-coded cryptocurrency watchlist is a temporary default universe, not the intended permanent product boundary.

---

## 6. Intentional Simulation Assumptions

Current behavior intentionally omits:

* Leverage beyond the 1.5x isolated margin of risk-engine crypto entries. Every other
  position stays at 1x.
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

Other assumptions:

* Position losses are floored at allocated margin.
* The legacy compatibility path retains configured allocation and fixed-percentage
  SL/TP when deterministic risk data or recorded dynamic targets are absent.
* Risk-enabled entries use deterministic equity/ATR sizing and a recorded dynamic stop
  price. A take-profit is recorded only when one is configured; none is by default.
* Paper fills carry no cost. The Financial Phase 1 scorecard subtracts a modeled taker
  cost of 0.08% per fill when it judges the strategy.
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

Current layout (package conversion of `trade_tool/market_data.py` into
`trade_tool/market_data/` happened in Phase 2A2):

```text
trading-tool/
├── app.py                        # thin entry point — dispatches CLI / Streamlit
├── panel.py, panel.cmd           # the panel for daily use (M11) and its start on this computer only
├── AGENTS.md                     # testing policy and review rules (Codex parts inactive)
├── ARCHITECTURE.md
├── BUGS.md
├── CLAUDE.md                     # Claude Code instructions and repository overview
├── DEVELOPMENT_PLAN.md           # order of work, maintainer decisions, issue list
├── EXTERNAL_DATA_INTEGRATION_PLAN.md  # external-data gates (#130)
├── PHASE_2A0_DESIGN.md           # Phase 2A0 design contract + implementation errata
├── PROJECT_STATUS.md             # operational status checkpoint (live facts)
├── docs/                         # Gate A validation guide and evidence
├── requirements.txt              # pinned runtime packages
├── requirements-dev.txt          # test tooling only (pytest, pytest-cov)
├── requirements-yahoo.txt        # optional pinned yfinance
├── trades.json                   # paper trade state (protected hash)
├── trade_tool/
│   ├── __init__.py
│   ├── config.py                 # StrategyConfig, WATCHLIST, constants
│   ├── instruments.py            # canonical domain models (Phase 2A1)
│   ├── models.py                 # TradeRecord, PositionRecord, Portfolio
│   ├── market_data/              # provider contract + adapters (Phase 2A2+)
│   │   ├── __init__.py           # DataFetcher compatibility re-export
│   │   ├── provider.py           # MarketDataProvider Protocol, results, errors
│   │   ├── service.py            # RoutePolicy + MarketDataService
│   │   ├── timing.py             # 24/7 timing/freshness utilities
│   │   ├── sessions.py           # venue session metadata (BINANCE/XIST/XNAS/XNYS)
│   │   ├── calendar.py, calendars/   # trading days of Borsa Istanbul with their sources
│   │   ├── bootstrap.py          # build_application_market_data_service (2A8B)
│   │   ├── validation.py         # strict daily OHLCV validation (Gate A)
│   │   ├── freshness.py, diagnostics.py  # candle freshness and provider health
│   │   ├── history.py            # local candle history for the replay (CSV + manifest)
│   │   ├── stock_history.py      # daily candles of BIST stocks on disk and their check (#208)
│   │   ├── bist_files.py         # official price files of Borsa Istanbul: one history per stock and a check (#231)
│   │   ├── bist_lists.py         # the exchange's Excel lists and the central bank's table (#242)
│   │   ├── us_history.py         # one-time fetch of the free US prices of Alpaca for the US test (#257)
│   │   ├── us_events.py, us_events.csv   # what that source lacks or gives wrongly, with official pages (#256, #257)
│   │   ├── evds.py               # daily series of the central bank for the panel: BIST 100 and dollar rate (#277)
│   │   ├── smoke_test_twelve_data.py, smoke_test_yahoo_finance.py  # live checks
│   │   └── providers/
│   │       ├── ccxt_crypto.py    # DataFetcher + CcxtCryptoProvider
│   │       ├── ccxt_history.py   # paged download of closed candles for history.py
│   │       ├── twelve_data.py    # TwelveDataProvider (daily equity)
│   │       ├── alpaca.py         # AlpacaProvider (US stocks and NYSE Arca funds, daily, with alpaca_keys only)
│   │       └── yahoo_finance.py  # YahooFinanceProvider (XIST daily, explicit opt-in)
│   ├── ai/                       # Phase 3A: schemas, mock, shadow service, audit store, observer of the scan loop
│   ├── panel/                    # M11: position size, state of the market, list, portfolio, pictures, the Turkish page and the daily message
│   ├── news/                     # Gate C: news record, provider contract, offline fake; no source yet (#223)
│   ├── stocks/                   # the daily stock strategies: one engine and signals; rules, data folder, judgement and command for BIST (DEC-8, M5) and for US stocks (DEC-11, M10); both ended; not used by the app
│   ├── sentiment.py
│   ├── indicators.py
│   ├── signals.py                # crypto 1H trend breakout + daily RSI/MACD signals
│   ├── scanner.py               # deterministic candidate ranking (Phase 2C)
│   ├── risk/                    # deterministic risk models/engine (Phase 2D)
│   ├── decision/                # decision models/engine/audit store (Phase 2E)
│   ├── execution.py             # paper execution + deterministic risk gate
│   ├── stops.py                 # dynamic ATR stops + legacy percentage fallback
│   ├── locking.py               # cross-process persistence lock
│   ├── reporting.py
│   ├── display.py
│   ├── pipeline.py
│   ├── replay/                   # replay of the crypto 1H rules over stored candles (M1)
│   │   ├── __main__.py           # command: replays a period or a round and writes its report
│   │   ├── entry_minutes.py      # command: the minutes after each signal, for limit orders
│   │   ├── report.py             # figures of a run, the DEC-1 limits and what follows from them
│   │   ├── runner.py             # candles to trades through the app's signal, risk and execution code
│   │   └── versions.py           # the versions V1 to V6 of DEC-1 as data
│   ├── cli.py
│   ├── watchlists.py             # WatchlistStore — canonical-ID watchlists (2A7B)
│   └── streamlit_app.py
├── tests/
│   ├── conftest.py
│   ├── test_*.py                 # Phase 1 unit suites (indicators, signals,
│   │                             #   portfolio, execution, persistence, pipeline,
│   │                             #   sentiment, eod_report, display, cli,
│   │                             #   streamlit_app, imports) + Phase 2A suites
│   │                             #   (instruments, market_data,
│   │                             #   market_data_bootstrap, market_data_provider,
│   │                             #   market_data_service, market_data_timing,
│   │                             #   market_data_sessions, ccxt_crypto_provider,
│   │                             #   twelve_data_provider, watchlists, scanner,
│   │                             #   risk, decision, automation_orchestrator)
│   ├── test_multi_market_characterization.py          # Phase 2A6A (offline)
│   └── test_multi_market_discovery_characterization.py # Phase 2A6B (offline)
└── tools/
    └── automation/               # unattended work-issue queue (V2), not in use (§39)
        ├── orchestrator.py
        ├── reviewer.py
        ├── policy.json
        ├── start.ps1
        └── README.md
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

**Implemented (Phase 2A1, `0ecb4fe`):** the canonical instrument domain now exists in
`trade_tool/instruments.py` — `Instrument` (opaque `canonical_id` identity,
asset-aware and venue-qualified), `AssetClass`, `MarketType`, `Timeframe`,
`ProviderInstrument`, `VenueSessionInfo`, `InstrumentSearchResult`, `AdjustmentPolicy`.
The design schema is fixed by `PHASE_2A0_DESIGN.md`; the implemented factories
(`Instrument.crypto`, `.equity`, `.etf`, `.index`) generate canonical IDs of the form:

```text
CRYPTO:BINANCE:SPOT:BTC-USDT
EQUITY:XIST:THYAO
EQUITY:XNAS:AAPL
```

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

**Implemented (Phase 2A2–2A3, `481286f` + slices 2A3A–D):** the provider abstraction
exists and `DataFetcher("binance")` is no longer a core code assumption — the legacy
fetcher lives behind the `CcxtCryptoProvider` adapter, with `DataFetcher` retained as a
backward-compatibility shim re-exported from `trade_tool/market_data/__init__.py`.

Implemented contract (`trade_tool/market_data/provider.py`):

```text
MarketDataProvider
├── search instruments
├── resolve instrument
├── fetch OHLCV
├── report supported timeframes
└── report capabilities
```

Concrete adapters (`trade_tool/market_data/providers/`):

```text
ccxt_crypto.py    — DataFetcher + CcxtCryptoProvider (crypto, Binance SPOT)
twelve_data.py    — TwelveDataProvider (daily equity, XIST/XNAS/XNYS)
alpaca.py         — AlpacaProvider (daily equity XNAS/XNYS and ETF ARCX; closed days only)
yahoo_finance.py  — YahooFinanceProvider (daily equity XIST; only when chosen)
```

Package boundaries were decided during Phase 2A and are documented in
`PHASE_2A0_DESIGN.md`.

Do not create empty equity, forex or additional crypto adapters in advance.

---

## 12. Instrument Discovery and Watchlists

**Status: implemented for the current bounded product slice, with original roadmap
deferrals.** Service-level search and canonical-ID watchlist persistence are exposed by
the Streamlit equity workflow and explicit CLI equity modes. Streamlit provides a
session-local bounded equity selection; CLI provides persisted-watchlist daily scanning;
and both surfaces provide a bounded unified crypto+equity daily scan. The hard-coded
`WATCHLIST` remains only the legacy crypto default. Multiple named watchlists,
ETF/INDEX application selection, and broader chart-only lookup remain future work.

The hard-coded `WATCHLIST` is retained as a legacy crypto default, not the
authoritative instrument universe.

Current and future concepts:

```text
DEFAULT_WATCHLIST
user watchlists
scan universes
instrument search
manual chart lookup
```

A user can currently search supported equities, analyze a selected result, add/remove
canonical IDs, and scan explicit bounded daily universes. Longer-term scope may allow a
user to:

* Maintain multiple watchlists.
* Open broader provider-supported asset classes through chart-only lookup.
* Define additional named or provider-scale scan universes subject to explicit bounds.

Watchlists and instrument metadata must not be silently stored inside `trades.json`.

Trade state and user market-selection state are different concerns.

---

## 13. On-Demand Access vs Universe Scanning

**Status: implemented for explicit bounded daily requests.** Search-driven on-demand
equity analysis exists in Streamlit and CLI. Streamlit has a session-local bounded
equity scan universe, CLI can scan the bounded persisted equity watchlist, and the
unified daily flow bounds the combined crypto+equity request. Broad, continuously
enumerated provider-scale scanning remains unimplemented and unapproved.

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

**Status: partially addressed.** Conservative equity session templates for XIST, XNAS
and XNYS exist (`trade_tool/market_data/sessions.py`), and the Twelve Data daily
equity adapter (`trade_tool/market_data/providers/twelve_data.py`) handles venue
mapping (canonical MICs), `RAW`/`SPLIT_ADJUSTED` adjustment mapping, and rejects
`TOTAL_RETURN` explicitly. A calendar of Borsa Istanbul's holidays, half
days and exceptional closures, 2013 to 2027, exists as data with a source for every day
(`trade_tool/market_data/calendars/xist.csv`, read by `trade_tool/market_data/calendar.py`, #203);
only the check of the stored BIST candles (`stock_history.py`, #208) reads it. The remaining items below (calendars of other venues, session-aware
freshness/gap derivation, delisting lifecycle, pre-market/after-hours policy) are not implemented
and remain future equity support work.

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

**Historical pre-fix checkpoint:** the catalogue below preserves behavior observed
before the later Phase 2B correctness work. It is not a statement of current defects;
current dispositions and evidence live in `BUGS.md`. The keyword-sentiment limitation
is the exception that remains current (BUGS D5).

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

This historical catalogue must not be used to reopen fixed defects or justify unrelated
architecture work.

---

# PART II — FORWARD ROADMAP

## 16. Phase 2A — Multi-Market Data Foundation

**Status: current application slice delivered; original roadmap items remain partial**
(see §37 for the authoritative slice mapping and retained deferrals).

Phase 2A is no longer the active implementation phase. Its remaining scope (use of the XIST
holiday/half-day calendar, calendars for XNAS and XNYS, intraday-equity and ETF/INDEX application
support) is deferred and does not block the already closed deterministic Phase 2D/2E layers.

Objective:

> Remove the fixed Binance/watchlist architecture as a permanent product limitation without changing trading strategy semantics yet.

Phase 2A is divided into small subphases. The per-subphase descriptions below are
roadmap text; authoritative completion status lives in §37.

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

**Status: final-closed** through issue #128 / PR #129 at `8cc2690`.

Implemented flow:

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

Financial Phase 1 breakout entries do not use the Phase 2C candidate score. They are
ranked by ATR distance past the broken level (smallest first), then by volume against its
20-candle average, then by a fixed liquidity order. An entry whose distance cannot be
computed is blocked. The ranking inputs are stored in the candidate metadata, so replay
reproduces the order.

`DecisionReplaySnapshot` captures the deterministic inputs at the planning boundary and
reproduces the pre-execution `planned_plan`. Runtime execution reconciliation produces
the `final_plan`. Those three records live together in `DecisionCycleAudit` and are
persisted through `DecisionAuditStore` in the separate decision-audit path, not in
`trades.json`.

This replay contract proves deterministic reproduction of one captured planning
boundary. It is not Phase 4's candle-by-candle historical strategy/AI evaluation and
does not claim a complete or immutable history of external market inputs. AI has no
authority in Phase 2E.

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

**Status: complete** (#133, closed 2026-12-27). Delivered by #144 / PR #145: `schemas.py`,
`provider.py` and `mock_provider.py`; by #147 / PR #198: `service.py` (the `DISABLED`/`SHADOW`
service); by #199 / PR #201: `audit.py` (the durable AI audit); by #206 / PR #211: `loop.py` and
`--ai-mode shadow` of the command line, with the mock. Only the command line imports the package,
and only for that option. Not built: any vendor adapter (M4-5 of the development plan), which also
needs a hard deadline in its network client.

Target package:

```text
trade_tool/ai/
├── schemas.py
├── provider.py
├── prompts.py
├── service.py
├── audit.py
├── loop.py
├── mock_provider.py
└── <vendor>_provider.py          # the first vendor is an open decision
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

The normalized news record and provider contract it needs exist in `trade_tool/news/` (#223). No
source is connected and no analyst exists.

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

Apply the phase-aware [testing policy in AGENTS.md](AGENTS.md#testing-policy): preserve the existing Phase 1/2 regression baseline and use minimal, meaningful, risk-based tests for Phase 3+. Safety-critical boundaries retain strict protection.

Core tests must not require:

* Live Binance.
* Live equity provider.
* Live news.
* AI availability.
* API keys.
* Streamlit server.
* Real `trades.json`.

Risk areas to assess for affected behavior (not a per-issue test checklist):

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

Every behavior-changing phase requires before/after behavioral evidence. For Phase 3+, reuse relevant regression coverage and add characterization only for a concrete risk not already protected.

---

## 34. Development Workflow

Planning and implementation are separate (since 2026-12-25):

* A planning chat turns approved decisions into GitHub issues. Each issue states the goal,
  exact scope, allowed files, acceptance criteria and validation.
* A separate implementation chat running Claude Sonnet delivers one issue at a time through
  `/work-issue <N>` and stops at a draft pull request.
* Financial design decisions (strategy rules, parameters, risk limits, markets, timeframes)
  come from the maintainer. Neither chat invents or changes them.
* The maintainer decides what gets merged.

Every mini-phase:

```text
1. Confirm clean Git state.
2. Confirm expected checkpoint.
3. Select and run risk-appropriate baseline validation (AGENTS.md testing policy).
4. Read only relevant architecture/bug sections plus affected code.
5. Define exact allowed files.
6. Implement one bounded scope.
7. Run focused tests.
8. Fix focused failures.
9. Run the full suite when required by risk, shared behavior/architecture impact, or an explicit issue/safety gate.
10. Run coverage only when it answers a concrete risk question or is explicitly required; test count is not a goal.
11. Run applicable compile/import or documentation/configuration checks.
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
* Run risk-appropriate baseline validation under the testing policy in `AGENTS.md`.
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

Phase 2A0     Multi-market contract                         COMPLETE (1a7a7af)
Phase 2A1     Instrument domain                             COMPLETE (0ecb4fe)
Phase 2A2     Market-data provider boundary                 COMPLETE (481286f)
Phase 2A3     Dynamic instrument/watchlist selection        PARTIAL (through 2A10D; retained deferrals below)
Phase 2A4     Market sessions and provider capabilities    PARTIAL (2A4A–C only)
Phase 2A5     First equity provider                         PARTIAL (2A5A–B; 2A8B wiring)
Phase 2A6     Multi-market characterization                 PARTIAL (offline delivered; Gate A cleared for XIST daily)

Phase 2B      Correctness and technical-debt fixes           DELIVERED SLICES
Phase 2C      Deterministic feature/scanner layer            CURRENT PRODUCT SCOPE COMPLETE (#92 / PR #93)
Phase 2D      Deterministic risk engine                      FINAL CLOSED (#114 / PR #115)
Phase 2E      Deterministic decision engine                  FINAL CLOSED (#128 / PR #129)

Fin. Phase 1  Crypto 1H trend-breakout strategy (paper)      RETIRED 2026-12-27 (PR #150; replay in M1, rounds in M2)

Phase 3A      AI infrastructure + SHADOW foundation          COMPLETE (#133; #144, #147, #199, #206); no vendor adapter
Phase 3B      AI news analyst — SHADOW
Phase 3C      AI market analyst — SHADOW
Phase 3D      AI post-trade reviewer

Phase 4       Historical replay and comparative evaluation   SPLIT: replay without AI is M1, comparison is M8

Phase 5       Controlled VETO_ONLY / ASSISTED experiments
```

Real-money execution remains outside the approved roadmap.

**Order of work.** The phase numbers are names, not an order. The order, the issue list and the
maintainer's decisions live in [`DEVELOPMENT_PLAN.md`](DEVELOPMENT_PLAN.md). Its milestones map
to this roadmap as follows:

| Milestone | Part of the roadmap |
|-----------|---------------------|
| M0 | Project base, no phase |
| M1 | Phase 4, only the replay without AI |
| M2, M3 | Financial Phase 1: strategy rounds, then the paper run |
| M4 | Phase 3A |
| M5 | Financial Phase 2 (BIST) |
| M6, M7 | Phase 3B, then Phases 3C and 3D |
| M8 | Phase 4, the comparison with AI |
| M9 | Phase 5, first step only (`VETO_ONLY` on paper) |
| M10 | Financial Phase 3 (US equities) |
| M11 | none: the panel for daily use (DEC-17) |

The replay comes before the rest of Phase 3 because an AI filter cannot be judged on top of a
strategy that may still be replaced.

**Two numbering schemes.** Roadmap "Phase 1" is the completed modularization. "Financial
Phase 1" is the first set of the maintainer's financial design decisions: crypto 1H paper
trading. Code comments, dashboard labels and PR #150 say "Phase 1" for that strategy.
Financial Phase 2 (BIST) and Financial Phase 3 (US equities) are later steps with no
approved design in this repository yet.

This §37 remains the single main roadmap of phases. Current operational evidence and remaining
scope live in [`PROJECT_STATUS.md`](PROJECT_STATUS.md). External-provider activation
gates and their owner issue #130 live in
[`EXTERNAL_DATA_INTEGRATION_PLAN.md`](EXTERNAL_DATA_INTEGRATION_PLAN.md); they do not
create a second product roadmap. "DELIVERED SLICES" for Phase 2B records the verified
named implementations without blanket-closing any unverified original target.

### Phase 2A slice mapping (original roadmap numbering → implemented slices)

The original roadmap numbered Phase 2A as six monolithic items (2A0–2A6). Implementation
was split into lettered slices; where the original roadmap wording and the implemented
slice names differ, this mapping is authoritative:

| Original roadmap item | Implemented slices | Status of the original item |
|-----------------------|--------------------|-----------------------------|
| 2A0 Multi-market contract | 2A0 (design contract, `1a7a7af`) | Complete |
| 2A1 Instrument domain | 2A1 (`0ecb4fe`) | Complete |
| 2A2 Provider boundary | 2A2 (`481286f`, includes module→package + `DataFetcher` shim) | Complete |
| 2A3 Dynamic instrument/watchlist selection | 2A3A routing service (`fc3c8c2`), 2A3B CCXT provider (`2cc33c7`), 2A3C pipeline routing (`be5b4b1`), 2A3D CLI/Streamlit wiring (`cfd71f3`); 2A7A–C; 2A8A–C; 2A9A–B; 2A10A–D | **Partial.** Current Streamlit and CLI equity search/analysis/watchlist flows and bounded scan universes are implemented. Multiple named watchlists, broader chart-only lookup and ETF/INDEX application support remain deferred |
| 2A4 Market sessions and capabilities | 2A4A timing/freshness contracts (`97558fb`), 2A4B service enrichment (`b79dfe6`, `7382d24`; PRs #3/#5), 2A4C remove CCXT timing guesses (`6ca260b`; PR #7) | **Partial.** 24/7 timing/freshness implemented. Session-aware freshness for non-24/7 venues (holidays, half-days) NOT implemented |
| 2A5 First equity provider | 2A5A Twelve Data daily equity adapter (`a5e617f`; PR #9), 2A5B equity session metadata (`674d305`; PR #11), Yahoo Finance XIST daily adapter (#141; PR #142) | **Partial.** Daily-only adapters; intraday equity history (original scorecard: mandatory) NOT implemented — documented deviation in `PHASE_2A0_DESIGN.md`. 2A8B wires the daily adapter into application composition when a `TWELVE_DATA_API_KEY` is supplied |
| 2A6 Multi-market characterization | 2A6A routing characterization (`2c14ab3`; PR #15), 2A6B discovery/identity/adjustment characterization (`25feef6`; PR #19, head commit `b485445`) | **Partial.** Offline characterization and current bounded search/watchlist application integration are delivered. Gate A is cleared for XIST daily through Yahoo Finance (PR #143); broad chart-only and ETF/INDEX support remain deferred |

### Phase 2A continuation slices (added after the original 2A0–2A6 plan)

The following slices were introduced during Phase 2A implementation and do not map
one-to-one to original roadmap items; their coverage of the original items is noted in
the table above:

| Slice | Issue / PR | Commit | What it implemented |
|-------|------------|--------|---------------------|
| 2A7A service-level search | #24 / #27 | `69918c5` | `MarketDataService.search_instruments` — capability-gated delegation with per-result validation, exact-mapping deduplication, deterministic ordering, single global limit |
| 2A7B canonical-ID watchlist persistence | #25 / #28; hardening #29 / #31 | `bd6931a`; `340769a` | `WatchlistStore` in `trade_tool/watchlists.py` — versioned, bounded, order-preserving, fail-closed JSON store of canonical IDs; hardening adds fail-closed UTF-8/duplicate-JSON-key load and ordered save input |
| 2A7C canonical Instrument analysis scan | #26 / #30 | `7cfad5a` | `run_instrument_scan` in `trade_tool/pipeline.py` — bounded duplicate-free canonical-ID scan through `MarketDataService`, explicit per-asset-class adjustment policy, per-instrument error isolation; analysis-only |
| 2A8A canonical-ID resolver | #32 / #35 | `8555436` | `instrument_from_canonical_id` in `trade_tool/instruments.py` — single fail-closed conversion boundary from persisted canonical IDs to runtime `Instrument` objects |
| 2A8B application market-data composition | #33 / #36 | `ed19eaf` | `build_application_market_data_service` in `trade_tool/market_data/bootstrap.py` — deterministic application composition factory; registers `TWELVE_DATA` only when a non-blank API key is supplied |
| 2A8C Streamlit equity search/watchlist/daily analysis | #34 / #37 | `9abe4e9` | First user-visible multi-market slice: explicit EQUITY search (XIST/XNAS/XNYS, limit 25), canonical-ID watchlist UI, explicit daily (`1d`) analysis; analysis-only, no execution |
| 2A9A direct searched-equity analysis | #62 / #63 | `463a026` | Analyze one exact search result without watchlist persistence; daily and analysis-only |
| 2A9B bounded Streamlit equity scan universe | #64 / #67 | `5c0a66d` | Session-local exact canonical-ID selection bounded to the persisted eligible equity watchlist |
| 2A10A CLI equity search | #65 / #68 | `87602de` | Explicit one-shot EQUITY discovery with deterministic output and secret redaction |
| 2A10B CLI equity analysis | #66 / #69 | `1b08bce` | Exact canonical-ID one-instrument daily analysis; no execution |
| 2A10C CLI equity watchlist | #70 / #71 | `024f419` | Canonical-ID list/add/remove operations through `WatchlistStore` |
| 2A10D CLI equity watchlist scan | #72 / #73 | `db72963` | Bounded daily watchlist analysis with per-item error isolation; no execution |

Automation infrastructure is orthogonal: PRs #13 (MVP) and #17 (V2) built the bounded
unattended issue queue (see Automation Governance below).

---

## 38. Immediate Next Step — the panel for daily use

State on 2027-01-02 (evidence in [`PROJECT_STATUS.md`](PROJECT_STATUS.md)):

* Phase 2D and Phase 2E are final-closed. Gate A is cleared for its bounded scope: XIST
  daily candles through Yahoo Finance (#132, #136 and #141 are closed).
* Phase 3A is complete (#133). The command line can have the offline mock watch its cycles
  (`--ai-mode shadow`); there is no vendor adapter.
* The strategies of Financial Phases 1 to 3 (crypto, BIST, US stocks) were judged on stored prices
  by limits that had been fixed before. None passed, and the app opens no new positions. Automatic
  trading is on hold, not given up: [`docs/AUTO_TRADING_CHECKPOINT.md`](docs/AUTO_TRADING_CHECKPOINT.md).

Next steps, with decisions and issues in [`DEVELOPMENT_PLAN.md`](DEVELOPMENT_PLAN.md):

```text
M11   Panel           built, with its daily message; open: a week of use (DEC-17)
M6    News            the record exists; the source follows from a study (DEC-9)
M4    First AI vendor waits for a strategy that has passed its replay
M3    Paper run       only for a strategy that has passed its replay
```

The panel is a second, separate page (`panel.py`) with a daily message (`trade_tool/panel/message.py`).
It reads prices, calculates and shows; it imports no execution code, opens no paper position and
never says buy or sell. Its figures are calculated without Streamlit (`market_state.py`, `portfolio.py`,
`position_size.py`), its pictures are made from them in `charts.py`, and only the sections of the page
ask for prices. Its sources follow §3.1 and §11: one adapter for each, chosen explicitly.

The replay reads the public Binance data that the app already uses. It covers the crypto
part of Gate E and nothing else; every other gate under #130 keeps its conditions. It gives AI
no authority: the comparison with AI (§27) still follows Phase 3.

Each step becomes one GitHub issue before implementation starts (§34).

The external activation contract is governed by
[`EXTERNAL_DATA_INTEGRATION_PLAN.md`](EXTERNAL_DATA_INTEGRATION_PLAN.md) and owner issue
#130. This checkpoint implies no provider substitution, AI authority or execution-authority
change.

Original Phase 2A deferrals remain explicit: no intraday equities and no ETF/INDEX application
support. An XIST holiday and half-day calendar exists as data (#203), read only by the check of the
stored BIST candles (#208), and XNAS and XNYS have none; the static daily session diagnostic is still conservative validation
context, not an authoritative exchange calendar. Any implementation for these areas requires a
separately approved issue; the current delivered application scope must not be described as
completing every original Phase 2A target.

---

## 39. Automation Governance

**Not in use.** Neither this queue nor the Codex workflow (`AGENTS.md`, `.agents/`,
`.codex/`) has been used since 2026-12-20. The code and rules stay for reference and apply
again only if the maintainer turns them back on. Current work follows §34.

The repository contains a bounded unattended issue-to-PR queue under
`tools/automation/` — see [`tools/automation/README.md`](tools/automation/README.md) for
the full operating manual. Its governance rules:

* Only issues labelled `automation-ready` are selected, lowest-numbered first.
* Work is bounded and fail-closed: a per-run merge limit, a clean-tree requirement,
  and `BLOCKED` (never partial approval) on any ambiguity or validation failure.
* Reviewer, tests, `trades.json` hash, and head-SHA gates remain mandatory before any
  merge: the built-in `trading-reviewer` must record an unambiguous `APPROVE`, the full
  `pytest` suite and `compileall` must pass, the protected `trades.json` hash must be
  unchanged, and the head SHA must be re-verified immediately before merging.
* Protected paths — including `.github/**`, `.claude/**`, `CLAUDE.md`,
  `ARCHITECTURE.md`, dependency files, and `tools/automation/**` — may be modified
  when an explicitly approved issue allows it, but they are never auto-merged. A PR
  touching a protected path stops at `READY_FOR_HUMAN`; human review and merge are
  required.
* Automation changes workflow mechanics only. It never changes architectural authority,
  trading semantics, or any rule in this document. The unattended queue touches
  protected paths only when an explicitly approved issue authorizes the change; the
  merge of such PRs always remains a human decision.
* Automation V2.2 (issue #38, PR #39) is merged. Its mechanics — optional estimated-USD
  caps, stale-queue revalidation, and terminal outcome reports — refine the queue
  without changing any governance rule above. Operational detail lives in
  [`tools/automation/README.md`](tools/automation/README.md) and
  [`docs/PROJECT_STATUS_HISTORY.md`](docs/PROJECT_STATUS_HISTORY.md).

## 40. Final Principle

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
